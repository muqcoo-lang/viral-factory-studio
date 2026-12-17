"""Isolated FP16 CUDA Real-ESRGAN x4plus Batch Upscale Worker (Viral Video Factory v6.0).

Loads RealESRGAN_x4plus.pth ONCE via spandrel in the ComfyUI CUDA runtime,
upscales every directory in the JSON manifest with 512x512 overlapping tiles,
resizes cleanly to target resolution with LANCZOS, and exits immediately so
Windows reclaims 100% of allocated VRAM and RAM.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image
import torch
from spandrel import ModelLoader


def _tile_upscale_rgb(
    model: torch.nn.Module,
    img_pil: Image.Image,
    *,
    device: torch.device,
    use_half: bool,
    tile_size: int = 512,
    tile_pad: int = 16,
    scale: int = 4,
) -> Image.Image:
    arr = np.asarray(img_pil.convert("RGB"), dtype=np.float32) / 255.0
    t_in = torch.from_numpy(arr).permute(2, 0, 1).unsqueeze(0).to(device)
    if use_half:
        t_in = t_in.half()

    _, _, h, w = t_in.shape
    if h <= tile_size and w <= tile_size:
        with torch.inference_mode():
            out = model(t_in)
    else:
        out_dtype = torch.float16 if use_half else torch.float32
        out = torch.zeros((1, 3, h * scale, w * scale), dtype=out_dtype, device=device)
        tiles_x = (w + tile_size - 1) // tile_size
        tiles_y = (h + tile_size - 1) // tile_size
        with torch.inference_mode():
            for y in range(tiles_y):
                for x in range(tiles_x):
                    ofs_x = x * tile_size
                    ofs_y = y * tile_size
                    in_x0 = max(ofs_x - tile_pad, 0)
                    in_x1 = min(ofs_x + tile_size + tile_pad, w)
                    in_y0 = max(ofs_y - tile_pad, 0)
                    in_y1 = min(ofs_y + tile_size + tile_pad, h)

                    patch = t_in[:, :, in_y0:in_y1, in_x0:in_x1]
                    patch_out = model(patch)

                    out_x0 = ofs_x * scale
                    out_x1 = min(ofs_x + tile_size, w) * scale
                    out_y0 = ofs_y * scale
                    out_y1 = min(ofs_y + tile_size, h) * scale

                    crop_x0 = (ofs_x - in_x0) * scale
                    crop_x1 = crop_x0 + (out_x1 - out_x0)
                    crop_y0 = (ofs_y - in_y0) * scale
                    crop_y1 = crop_y0 + (out_y1 - out_y0)

                    out[:, :, out_y0:out_y1, out_x0:out_x1] = patch_out[:, :, crop_y0:crop_y1, crop_x0:crop_x1]

    out_np = out.squeeze(0).float().clamp(0.0, 1.0).permute(1, 2, 0).cpu().numpy()
    return Image.fromarray((out_np * 255.0).round().astype(np.uint8))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    args = parser.parse_args()

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    model_path = Path(manifest["model_path"])
    if not model_path.is_file():
        raise FileNotFoundError(f"Real-ESRGAN weight missing: {model_path}")

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    use_half = device.type == "cuda"

    t0 = time.monotonic()
    descriptor = ModelLoader().load_from_file(str(model_path))
    model = descriptor.model.eval().to(device)
    if use_half:
        model = model.half()
    scale = int(getattr(descriptor, "scale", 4) or 4)

    total_done = 0
    for item in manifest.get("jobs", []):
        in_dir = Path(item["input_dir"])
        out_dir = Path(item["output_dir"])
        tw = int(item["target_w"])
        th = int(item["target_h"])
        out_dir.mkdir(parents=True, exist_ok=True)
        frames = sorted(in_dir.glob("*.png"))
        for fp in frames:
            out_fp = out_dir / fp.name
            if out_fp.is_file() and out_fp.stat().st_size > 1000:
                continue
            with Image.open(fp) as im:
                up = _tile_upscale_rgb(model, im, device=device, use_half=use_half, scale=scale)
            if up.size != (tw, th):
                up = up.resize((tw, th), Image.Resampling.LANCZOS)
            up.save(out_fp, format="PNG")
            total_done += 1

    # Explicit cleanup before exit
    del model, descriptor
    if device.type == "cuda":
        torch.cuda.empty_cache()
    print(json.dumps({"ok": True, "frames_upscaled": total_done, "elapsed_sec": round(time.monotonic() - t0, 2)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
