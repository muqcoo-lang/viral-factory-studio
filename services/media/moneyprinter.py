"""Optional same-machine MoneyPrinterTurbo client. No automatic fallback or retries."""
import json
import re
from http.client import HTTPConnection
from pathlib import Path


def _request(port, method, path, body=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request(method, path, json.dumps(body) if body else None,
                     {"Content-Type": "application/json"})
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            raise RuntimeError(f"MoneyPrinterTurbo HTTP {response.status}")
        return json.loads(response.read(4_000_000))
    finally:
        conn.close()


def submit(port, script, audio, clips, *, isolated_server_verified=False):
    # The caller must independently verify outbound network isolation.
    if isolated_server_verified is not True:
        raise PermissionError("Sunucunun dış ağ erişimi doğrulanmadı.")
    paths = [Path(p).resolve(strict=True) for p in [audio, *clips]]
    if not script.strip() or len(paths) < 2 or not all(p.is_file() for p in paths):
        raise ValueError("Metin, ses ve en az bir video gerekli.")
    routes = _request(port, "GET", "/openapi.json")["paths"]
    if "post" not in routes.get("/api/v1/videos", {}) or "get" not in routes.get("/api/v1/tasks/{task_id}", {}):
        raise RuntimeError("Uyumsuz MoneyPrinterTurbo API")
    result = _request(port, "POST", "/api/v1/videos", {
        "video_subject": script[:80], "video_script": script, "video_terms": "local",
        "video_source": "local", "custom_audio_file": str(paths[0]),
        "video_materials": [{"provider": "local", "url": str(p)} for p in paths[1:]],
        "bgm_type": "", "subtitle_enabled": False, "n_threads": 1,
    })
    return result["data"]["task_id"]


def status(port, task_id):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", task_id):
        raise ValueError("Geçersiz görev kimliği")
    return _request(port, "GET", "/api/v1/tasks/" + task_id)["data"]

def render_local(video, narration, output):
    """Run in the isolated MoneyPrinterTurbo environment with its repo on PYTHONPATH.

    The input is an ordered picture edit. Never let stock search reorder scenes.
    """
    from app.models.schema import VideoParams
    from app.services.video import generate_video

    picture, audio = (Path(p).resolve(strict=True) for p in (video, narration))
    target = Path(output).resolve()
    if target.exists():
        raise FileExistsError(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    params = VideoParams(video_subject="Studio", video_source="local", video_aspect="9:16",
                         subtitle_enabled=False, bgm_type="", bgm_file="", n_threads=2)
    generate_video(str(picture), str(audio), "", str(target), params)
    if not target.is_file() or not target.stat().st_size:
        raise RuntimeError("MoneyPrinterTurbo çıktı üretmedi.")
    return target


def finish_studio_video(picture, settings):
    """Run MoviePy and MoneyPrinterTurbo outside the Studio dependency environment."""
    import os
    import subprocess
    import uuid
    root = (settings.app_root / "media" / "uploads" / "_staging").resolve()
    picture = Path(picture).resolve(strict=True)
    if picture.parent != root or picture.suffix.lower() != ".mp4":
        raise ValueError("Geçersiz Studio video girdisi")
    audio = picture.with_suffix(".narration.wav").resolve(strict=True)
    if audio.parent != root:
        raise ValueError("Geçersiz anlatım yolu")
    repo = Path(os.environ.get("VF_MPT_ROOT", "E:/AI_Models/MoneyPrinterTurbo"))
    python = settings.app_root / "runtime/mpt/Scripts/python.exe"
    output = root / ("master_" + uuid.uuid4().hex + ".mp4")
    env = os.environ.copy()
    env.update(PYTHONPATH=str(repo), IMAGEIO_FFMPEG_EXE=str(settings.resolved_ffmpeg_bin),
               FFMPEG_BINARY=str(settings.resolved_ffmpeg_bin))
    try:
        subprocess.run([str(python), str(Path(__file__).resolve()), str(picture),
                        str(audio), str(output)], env=env, cwd=repo, timeout=1800, check=True)
    except Exception:
        output.unlink(missing_ok=True)
        raise
    return output

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    for name in ("video", "narration", "output"):
        parser.add_argument(name)
    print(render_local(**vars(parser.parse_args())))
