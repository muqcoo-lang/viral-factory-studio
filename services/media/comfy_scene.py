"""Local SDXL Turbo scene plates. Only built-in ComfyUI nodes are used."""
import json
import time
from http.client import HTTPConnection
from urllib.parse import urlencode
from pathlib import Path


def request(path, data=None, binary=False):
    conn = HTTPConnection("127.0.0.1", 8188, timeout=60)
    try:
        conn.request("GET" if data is None else "POST", path,
                     None if data is None else json.dumps(data), {"Content-Type":"application/json"})
        response = conn.getresponse()
        raw = response.read()
        if response.status != 200:
            raise RuntimeError(f"ComfyUI {response.status}: {raw[:500]!r}")
        return raw if binary else (json.loads(raw) if raw else None)
    finally:
        conn.close()


def scene(prompt, output, seed=42, checkpoint="sd_xl_turbo_1.0_fp16.safetensors"):
    if not prompt.strip() or Path(output).exists():
        raise ValueError("Sahne açıklaması ve yeni bir çıktı yolu gerekli.")
    def node(kind, **inputs):
        return dict(class_type=kind, inputs=inputs)
    graph = {
        "1":node("CheckpointLoaderSimple",ckpt_name=checkpoint),
        "2":node("CLIPTextEncode",clip=["1",1],text=prompt),
        "3":node("CLIPTextEncode",clip=["1",1],text=""),
        "4":node("EmptyLatentImage",width=576,height=1024,batch_size=1),
        "5":node("KSampler",model=["1",0],positive=["2",0],negative=["3",0],
                 latent_image=["4",0],seed=seed,steps=3,cfg=1.0,sampler_name="euler_ancestral",
                 scheduler="normal",denoise=1.0),
        "6":node("VAEDecode",samples=["5",0],vae=["1",2]),
        "7":node("SaveImage",images=["6",0],filename_prefix="ViralFactory"),
    }
    task = request("/prompt", {"prompt":graph})["prompt_id"]
    for _ in range(600):
        item = request("/history/"+task).get(task)
        if item:
            if item["status"]["status_str"] != "success":
                raise RuntimeError(str(item["status"]["messages"])[-800:])
            image = item["outputs"]["7"]["images"][0]
            raw = request("/view?"+urlencode(image),binary=True)
            if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("Geçersiz PNG")
            with Path(output).open("xb") as stream:
                stream.write(raw)
            return task
        time.sleep(1)
    raise TimeoutError(task)
