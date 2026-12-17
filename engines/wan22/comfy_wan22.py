"""Wan 2.2 TI2V 5B execution engine via app-owned ComfyUI on 127.0.0.1:8189.

Strictly lifecycle-managed by AIResourceOrchestrator:
- Never reuses or kills user's own external ComfyUI instance (e.g. port 8188).
- Launches isolated app-owned ComfyUI server on 127.0.0.1:8189 bound in Windows Job Object.
- Dynamically verifies ComfyUI /object_info node schemas before queuing prompts.
- Keeps ComfyUI warm across sequential scenes of ONE job, then terminates cleanly
  and verifies GPU VRAM release at the end of Stage 3.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
import urllib.parse
from pathlib import Path
from typing import Any

import httpx

from services.models.model_manager import (
    MODEL_CATALOG,
    get_storage_root,
    resolve_comfy_root,
    resolve_model_target_path,
)
from services.orchestrator.ai_resource_orchestrator import get_orchestrator
from vf_core.config import get_settings

APP_COMFY_HOST = "127.0.0.1"
APP_COMFY_PORT = 8189
ORCH_KEY_COMFY = "comfyui_wan22_8189"


def _comfy_python_exe() -> Path:
    cfg = get_settings()
    cand = cfg.app_root / "runtime" / "comfy" / "Scripts" / "python.exe"
    if cand.is_file():
        return cand
    cand2 = Path(os.environ.get("LOCALAPPDATA", "")) / "ViralFactoryAI" / "runtime" / "comfy" / "Scripts" / "python.exe"
    if cand2.is_file():
        return cand2
    return Path("python")


def _port_open(host: str, port: int, timeout: float = 0.8) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class ComfyWan22Engine:
    """Manages app-owned ComfyUI process on port 8189 and Wan 2.2 / Real-ESRGAN workflows."""

    def __init__(self, host: str = APP_COMFY_HOST, port: int = APP_COMFY_PORT) -> None:
        self.host = host
        self.port = port
        self.base_url = f"http://{host}:{port}"
        self.comfy_root = resolve_comfy_root(get_storage_root())
        self._object_info_cache: dict[str, Any] = {}

    def is_healthy(self, timeout: float = 2.5) -> bool:
        try:
            with httpx.Client(timeout=timeout) as client:
                r = client.get(f"{self.base_url}/system_stats")
                return r.status_code == 200
        except Exception:
            return False

    def ensure_started(
        self,
        *,
        vram_flags: tuple[str, ...] | list[str] = ("--lowvram", "--disable-auto-launch"),
        job_id: str | None = None,
        timeout_sec: float = 90.0,
    ) -> dict[str, Any]:
        """Boot app-owned ComfyUI on port 8189 if not already up; wait until /system_stats responds."""
        if self.is_healthy():
            return {"started": False, "already_running": True, "url": self.base_url}

        py = _comfy_python_exe()
        main_py = self.comfy_root / "main.py"
        if not main_py.is_file():
            raise FileNotFoundError(f"ComfyUI main.py bulunamadı: {main_py}")

        # Pick an alternate free port only if an orphaned non-healthy process holds 8189
        if _port_open(self.host, self.port):
            self.stop(force_if_unowned=False)
            if _port_open(self.host, self.port):
                raise RuntimeError(f"Port {self.port} başka bir işlem tarafından kullanılıyor.")

        out_dir = get_settings().data_root / "comfy_outputs"
        tmp_dir = get_settings().data_root / "comfy_temp"
        in_dir = get_settings().data_root / "comfy_input"
        for d in (out_dir, tmp_dir, in_dir):
            d.mkdir(parents=True, exist_ok=True)

        cmd = [
            str(py),
            "-u",
            str(main_py),
            "--listen",
            self.host,
            "--port",
            str(self.port),
            "--output-directory",
            str(out_dir),
            "--temp-directory",
            str(tmp_dir),
            "--input-directory",
            str(in_dir),
            *list(vram_flags),
        ]
        log_path = get_settings().logs_dir / "comfyui_wan22_8189.log"
        orch = get_orchestrator()
        mp = orch.spawn_managed_process(
            ORCH_KEY_COMFY,
            cmd,
            model_id="Wan2.2-TI2V-5B",
            engine="comfyui",
            port=self.port,
            cwd=self.comfy_root,
            job_id=job_id,
            log_path=log_path,
        )

        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            if self.is_healthy(timeout=2.0):
                self._object_info_cache.clear()
                return {"started": True, "pid": mp.pid, "in_job_object": mp.in_job_object, "url": self.base_url}
            time.sleep(1.5)

        self.stop()
        raise TimeoutError(f"ComfyUI (port {self.port}) {timeout_sec}s içinde yanıt vermedi; log: {log_path}")

    def stop(self, *, force_if_unowned: bool = False) -> dict[str, Any]:
        """Ask ComfyUI to free VRAM then terminate our app-owned child process tree."""
        try:
            with httpx.Client(timeout=4.0) as client:
                client.post(f"{self.base_url}/free", json={"unload_models": True, "free_memory": True})
        except Exception:
            pass
        self._object_info_cache.clear()
        return get_orchestrator().stop_owned_process(ORCH_KEY_COMFY)

    def get_object_info(self, node_name: str) -> dict[str, Any]:
        if node_name in self._object_info_cache:
            return self._object_info_cache[node_name]
        with httpx.Client(timeout=15.0) as client:
            r = client.get(f"{self.base_url}/object_info/{node_name}")
            r.raise_for_status()
            data = r.json()
            self._object_info_cache[node_name] = data
            return data

    def _queue_and_wait(self, graph: dict[str, Any], *, timeout_sec: float = 900.0) -> dict[str, Any]:
        with httpx.Client(timeout=30.0) as client:
            res = client.post(f"{self.base_url}/prompt", json={"prompt": graph})
            if res.status_code != 200:
                raise RuntimeError(f"ComfyUI /prompt hata {res.status_code}: {res.text[:600]}")
            prompt_id = res.json()["prompt_id"]

        deadline = time.monotonic() + timeout_sec
        with httpx.Client(timeout=15.0) as client:
            while time.monotonic() < deadline:
                if get_orchestrator()._cancelled:
                    try:
                        client.post(f"{self.base_url}/interrupt", json={})
                    except Exception:
                        pass
                    raise RuntimeError("Üretim kullanıcı tarafından iptal edildi.")
                hist_res = client.get(f"{self.base_url}/history/{prompt_id}")
                if hist_res.status_code == 200:
                    hist = hist_res.json()
                    item = hist.get(prompt_id)
                    if item:
                        st = item.get("status") or {}
                        if st.get("status_str") == "error":
                            raise RuntimeError(f"ComfyUI node hatası: {json.dumps(st.get('messages', []))[-1000:]}")
                        if st.get("completed", True) or item.get("outputs"):
                            return {"prompt_id": prompt_id, "history": item}
                time.sleep(1.0)
        raise TimeoutError(f"ComfyUI görevi {timeout_sec}s içinde tamamlanmadı ({prompt_id})")

    def _stage_input_image(self, image_path: Path) -> str:
        """Copy reference/start image into app-owned ComfyUI input dir and return filename."""
        in_dir = get_settings().data_root / "comfy_input"
        in_dir.mkdir(parents=True, exist_ok=True)
        dest_name = f"vf_{int(time.time() * 1000)}_{image_path.name}"
        dest = in_dir / dest_name
        shutil.copy2(image_path, dest)
        return dest_name

    def generate_scene_clip(
        self,
        *,
        positive_prompt: str,
        negative_prompt: str,
        output_mp4: Path,
        width: int = 480,
        height: int = 832,
        length: int = 33,
        fps: int = 16,
        steps: int = 12,
        cfg: float = 5.0,
        seed: int = 42,
        wan_model_id: str = "wan22_ti2v_5b_q5",
        start_image_path: Path | None = None,
        timeout_sec: float = 900.0,
    ) -> dict[str, Any]:
        """Generate a real MP4 scene clip with Wan 2.2 TI2V 5B (T2V or I2V)."""
        self.ensure_started()

        wan_spec = MODEL_CATALOG.get(wan_model_id)
        clip_spec = MODEL_CATALOG["umt5_xxl_q4"]
        vae_spec = MODEL_CATALOG["wan22_vae"]

        # Verify files exist on disk (support both MODEL_CATALOG IDs and custom unet/diffusion_models filenames)
        wan_filename = wan_spec.filename if wan_spec is not None else str(wan_model_id).strip()
        if wan_spec is not None:
            wan_path = resolve_model_target_path(wan_spec)
            if not wan_path.is_file():
                raise FileNotFoundError(f"Gerekli Wan 2.2 modeli eksik: {wan_path}")
        else:
            comfy_m = self.comfy_root / "models"
            cand_unet = comfy_m / "unet" / wan_filename
            cand_diff = comfy_m / "diffusion_models" / wan_filename
            if not cand_unet.is_file() and not cand_diff.is_file():
                # Fallback search inside subdirectories of unet/diffusion_models
                matched = next(
                    (
                        p
                        for sub in ("unet", "diffusion_models")
                        if (comfy_m / sub).is_dir()
                        for p in (comfy_m / sub).rglob(Path(wan_filename).name)
                        if p.is_file()
                    ),
                    None,
                )
                if matched is None:
                    raise FileNotFoundError(f"Seçili yerel video modeli bulunamadı: {wan_filename}")
                sub_root = comfy_m / ("unet" if (comfy_m / "unet") in matched.parents else "diffusion_models")
                wan_filename = str(matched.relative_to(sub_root)).replace("\\", "/")

        for sp in (clip_spec, vae_spec):
            p = resolve_model_target_path(sp)
            if not p.is_file():
                raise FileNotFoundError(f"Gerekli Wan 2.2 modeli eksik: {p}")

        # Verify exact CLIPLoaderGGUF type options from live ComfyUI
        clip_info = self.get_object_info("CLIPLoaderGGUF")
        clip_req = (clip_info.get("CLIPLoaderGGUF", {}).get("input", {}).get("required", {}))
        type_choices = clip_req.get("type", [[]])[0] if "type" in clip_req else ["wan"]
        clip_type = "wan" if "wan" in type_choices else (type_choices[0] if type_choices else "wan")

        # Dimensions strictly multiple of 32 and length strictly (4k+1)
        w = max(256, (int(width) // 32) * 32)
        h = max(256, (int(height) // 32) * 32)
        n_frames = ((max(9, int(length)) - 1) // 4) * 4 + 1

        if wan_filename.lower().endswith(".safetensors"):
            loader_node = {"class_type": "UNETLoader", "inputs": {"unet_name": wan_filename, "weight_dtype": "default"}}
        else:
            loader_node = {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": wan_filename}}

        graph: dict[str, Any] = {
            "1": loader_node,
            "2": {"class_type": "CLIPLoaderGGUF", "inputs": {"clip_name": clip_spec.filename, "type": clip_type}},
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": vae_spec.filename}},
            "4": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": 8.0}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": positive_prompt}},
            "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": negative_prompt}},
        }

        latent_inputs: dict[str, Any] = {
            "vae": ["3", 0],
            "width": w,
            "height": h,
            "length": n_frames,
            "batch_size": 1,
        }
        if start_image_path and Path(start_image_path).is_file():
            img_name = self._stage_input_image(Path(start_image_path))
            graph["12"] = {"class_type": "LoadImage", "inputs": {"image": img_name}}
            latent_inputs["start_image"] = ["12", 0]

        graph["7"] = {"class_type": "Wan22ImageToVideoLatent", "inputs": latent_inputs}
        graph["8"] = {
            "class_type": "KSampler",
            "inputs": {
                "model": ["4", 0],
                "positive": ["5", 0],
                "negative": ["6", 0],
                "latent_image": ["7", 0],
                "seed": int(seed),
                "steps": int(steps),
                "cfg": float(cfg),
                "sampler_name": "uni_pc",
                "scheduler": "simple",
                "denoise": 1.0,
            },
        }
        graph["9"] = {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}}
        # Save frames as PNGs via built-in SaveImage, then assemble crisply via FFmpeg NVENC/H264
        # (Zero ambiguity across ComfyUI SaveVideo schema versions and gives direct contact-sheet inspection!)
        prefix = f"wan22_{int(time.time() * 1000)}_{seed}"
        graph["10"] = {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": prefix}}

        t0 = time.monotonic()
        res = self._queue_and_wait(graph, timeout_sec=timeout_sec)
        outputs = (res["history"].get("outputs") or {}).get("10", {})
        images = outputs.get("images") or []
        if not images:
            raise RuntimeError("Wan 2.2 çıktısında kare bulunamadı.")

        frame_dir = output_mp4.parent / f"_frames_{prefix}"
        frame_dir.mkdir(parents=True, exist_ok=True)
        frame_paths: list[Path] = []
        with httpx.Client(timeout=30.0) as client:
            for idx, img_meta in enumerate(images):
                qs = urllib.parse.urlencode(
                    {
                        "filename": img_meta["filename"],
                        "subfolder": img_meta.get("subfolder", ""),
                        "type": img_meta.get("type", "output"),
                    }
                )
                r = client.get(f"{self.base_url}/view?{qs}")
                r.raise_for_status()
                fp = frame_dir / f"frame_{idx:04d}.png"
                fp.write_bytes(r.content)
                frame_paths.append(fp)

        output_mp4.parent.mkdir(parents=True, exist_ok=True)
        self._encode_frames_to_mp4(frame_dir, output_mp4, fps=fps)
        elapsed = round(time.monotonic() - t0, 2)
        return {
            "ok": True,
            "prompt_id": res["prompt_id"],
            "output_mp4": str(output_mp4),
            "frame_dir": str(frame_dir),
            "frame_count": len(frame_paths),
            "fps": fps,
            "width": w,
            "height": h,
            "seed": seed,
            "steps": steps,
            "mode": "i2v" if (start_image_path and Path(start_image_path).is_file()) else "t2v",
            "elapsed_sec": elapsed,
            "size_bytes": output_mp4.stat().st_size if output_mp4.is_file() else 0,
        }

    def generate_reference_image_comfy(
        self,
        *,
        positive_prompt: str,
        negative_prompt: str,
        output_png: Path,
        width: int = 576,
        height: int = 1024,
        seed: int = 42,
        checkpoint: str = "sd_xl_turbo_1.0_fp16.safetensors",
    ) -> Path:
        """Fallback ComfyUI SDXL-Turbo generator if checkpoint exists in ComfyUI checkpoints."""
        ckpt = self.comfy_root / "models" / "checkpoints" / checkpoint
        if not ckpt.is_file():
            raise FileNotFoundError(f"ComfyUI checkpoint bulunamadı: {ckpt}")
        self.ensure_started()
        graph = {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": checkpoint}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["1", 1], "text": positive_prompt}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["1", 1], "text": negative_prompt}},
            "4": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
            "5": {
                "class_type": "KSampler",
                "inputs": {
                    "model": ["1", 0],
                    "positive": ["2", 0],
                    "negative": ["3", 0],
                    "latent_image": ["4", 0],
                    "seed": int(seed),
                    "steps": 4,
                    "cfg": 1.2,
                    "sampler_name": "euler_ancestral",
                    "scheduler": "normal",
                    "denoise": 1.0,
                },
            },
            "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
            "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": f"ref_{seed}"}},
        }
        res = self._queue_and_wait(graph, timeout_sec=180.0)
        imgs = ((res["history"].get("outputs") or {}).get("7", {})).get("images") or []
        if not imgs:
            raise RuntimeError("Referans görsel üretilemedi.")
        qs = urllib.parse.urlencode({"filename": imgs[0]["filename"], "subfolder": imgs[0].get("subfolder", ""), "type": imgs[0].get("type", "output")})
        with httpx.Client(timeout=30.0) as client:
            r = client.get(f"{self.base_url}/view?{qs}")
            r.raise_for_status()
            output_png.parent.mkdir(parents=True, exist_ok=True)
            output_png.write_bytes(r.content)
        return output_png

    def upscale_image_comfy(self, input_image: Path, output_image: Path, *, target_w: int, target_h: int) -> Path:
        """Upscale an image frame/poster via RealESRGAN_x4plus + Lanczos scale in ComfyUI."""
        self.ensure_started()
        img_name = self._stage_input_image(input_image)
        graph = {
            "1": {"class_type": "LoadImage", "inputs": {"image": img_name}},
            "2": {"class_type": "UpscaleModelLoader", "inputs": {"model_name": "RealESRGAN_x4plus.pth"}},
            "3": {"class_type": "ImageUpscaleWithModel", "inputs": {"upscale_model": ["2", 0], "image": ["1", 0]}},
            "4": {
                "class_type": "ImageScale",
                "inputs": {
                    "image": ["3", 0],
                    "upscale_method": "lanczos",
                    "width": int(target_w),
                    "height": int(target_h),
                    "crop": "disabled",
                },
            },
            "5": {"class_type": "SaveImage", "inputs": {"images": ["4", 0], "filename_prefix": f"up_{int(time.time()*1000)}"}},
        }
        res = self._queue_and_wait(graph, timeout_sec=180.0)
        imgs = ((res["history"].get("outputs") or {}).get("5", {})).get("images") or []
        if not imgs:
            raise RuntimeError("Real-ESRGAN upscale çıktısı boş.")
        qs = urllib.parse.urlencode({"filename": imgs[0]["filename"], "subfolder": imgs[0].get("subfolder", ""), "type": imgs[0].get("type", "output")})
        with httpx.Client(timeout=30.0) as client:
            r = client.get(f"{self.base_url}/view?{qs}")
            r.raise_for_status()
            output_image.parent.mkdir(parents=True, exist_ok=True)
            output_image.write_bytes(r.content)
        return output_image

    @staticmethod
    def _encode_frames_to_mp4(frame_dir: Path, output_mp4: Path, *, fps: int = 16) -> None:
        ffmpeg = str(get_settings().resolved_ffmpeg_bin)
        pattern = str(frame_dir / "frame_%04d.png")
        # Try NVENC first, fallback cleanly to libx264 if NVENC unavailable
        for vcodec_args in (
            ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "20"],
            ["-c:v", "libx264", "-preset", "medium", "-crf", "18"],
        ):
            cmd = [
                ffmpeg,
                "-y",
                "-framerate",
                str(fps),
                "-i",
                pattern,
                *vcodec_args,
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(output_mp4),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
            if proc.returncode == 0 and output_mp4.is_file() and output_mp4.stat().st_size > 1000:
                return
        raise RuntimeError(f"FFmpeg kare birleştirme başarısız: {proc.stderr[-600:] if 'proc' in locals() else ''}")


_WAN_ENGINE: ComfyWan22Engine | None = None


def get_wan22_engine() -> ComfyWan22Engine:
    global _WAN_ENGINE
    if _WAN_ENGINE is None:
        _WAN_ENGINE = ComfyWan22Engine()
    return _WAN_ENGINE
