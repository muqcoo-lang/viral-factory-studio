"""Single-worker portable installs using fixed URLs, sizes and checksums."""

from pathlib import Path, PurePosixPath
import hashlib, json, os, shutil, stat, subprocess, tempfile, threading, uuid, zipfile, ssl, platform
import httpx
from vf_core.config import get_settings
from services.models.model_manager import (
    MODEL_CATALOG,
    get_storage_root,
    resolve_comfy_root,
    resolve_model_target_path,
)

PINS = json.loads(Path(__file__).with_name("packages.json").read_text())
TOOLS = {"ffmpeg": ["bin/ffmpeg.exe", "bin/ffprobe.exe"], "blender": ["blender.exe"]}
LABELS = {
    "ffmpeg": "FFmpeg + FFprobe",
    "blender": "Blender 4.5 LTS",
    "qwen4b": "Qwen3 4B · Q4",
    "qwen8b": "Qwen3 8B · Q4",
    "wan22_ti2v_5b_q4": "Wan 2.2 TI2V 5B · Q4",
    "wan22_ti2v_5b_q5": "Wan 2.2 TI2V 5B · Q5",
    "umt5_xxl_q4": "UMT5 XXL · Q4",
    "wan22_vae": "Wan 2.2 VAE",
    "realesrgan_x4plus": "Real-ESRGAN x4",
    "vox": "VoxCPM2",
}
JOB = {"status": "idle"}
LOCK = threading.RLock()
STOP = threading.Event()


class Failure(Exception):
    pass


class Cancelled(Exception):
    pass


def check():
    if STOP.is_set():
        raise Cancelled()


def job(**fields):
    with LOCK:
        JOB.update(fields)
        return dict(JOB)


def cancel(token):
    with LOCK:
        if token == JOB.get("id") and JOB["status"] == "running":
            STOP.set()
        return job()


def ready_tool(key, paths):
    for p in paths:
        if not p.is_file():
            return False
        try:
            r = subprocess.run(
                [str(p), "--version" if key == "blender" else "-version"],
                capture_output=True,
                stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=15,
            )
            if r.returncode or p.stem.lower().encode() not in (r.stdout + r.stderr).lower():
                return False
        except (OSError, subprocess.TimeoutExpired):
            return False
    return True


def tools(k):
    cfg = get_settings()
    return (
        [cfg.resolved_blender_bin] if k == "blender" else [cfg.resolved_ffmpeg_bin, cfg.resolved_ffprobe_bin]
    )


def dest(k, root):
    if k in TOOLS:
        return get_settings().app_root / "runtime" / k
    if k == "vox":
        return root / "VoxCPM2"
    if k.startswith("qwen"):
        return root / "gguf" / PINS[k][0][1]
    return resolve_model_target_path(MODEL_CATALOG[k], root)


def matches(k, p):
    try:
        for _, name, size, _ in PINS[k]:
            f = p / name if k == "vox" else p
            if not f.is_file() or f.stat().st_size != size:
                return False
        return True
    except OSError:
        return False


def disk(p):
    try:
        p = p.absolute()
        while not p.exists() and p.parent != p:
            p = p.parent
        return str(p.stat().st_dev), shutil.disk_usage(p).free
    except OSError:
        return "", 0


def windows():
    return os.name == "nt" and platform.machine().lower() in ("amd64", "x86_64")


def scan():
    from services.ai_providers.hardware_advisor import scan_installed_local_models, probe_voxcpm2_status
    from services.ai_providers.router_v7 import _load_raw_state
    from vf_core.hardware import query_nvidia_gpu

    root = get_storage_root()
    comfy = resolve_comfy_root(root)
    has_comfy = (comfy / "main.py").is_file()
    plugin = any("gguf" in p.name.lower() and p.is_dir() for p in (comfy / "custom_nodes").glob("*"))
    vram = query_nvidia_gpu().vram_total_mb or 0
    voice = probe_voxcpm2_status().get("installed", False)
    warning = ""
    try:
        models = scan_installed_local_models(
            root, _load_raw_state().get("custom_model_scan_dirs", []), vram_mb_hint=vram
        )["models"]
    except Exception:
        models = []
        warning = "Ek model dizinleri okunamadı."
    names = [m["id"] for m in models if m.get("slot") == "director"]
    items = []
    for k, title in LABELS.items():
        target = path = dest(k, root)
        volume, free = disk(path.parent)
        size = sum(a[2] for a in PINS[k])
        need = size + {"ffmpeg": 650 * 1024**2, "blender": 2 * 1024**3}.get(k, 0)
        if k in TOOLS:
            files = tools(k)
            found = ready_tool(k, files)
            if found:
                path = files[0]
        else:
            found = matches(k, path)
            if not found and k.startswith("qwen"):
                for m in models:
                    p = Path(m.get("path") or "")
                    if p.name.lower() == path.name.lower() and matches(k, p):
                        found, path = True, p
                        break
            if not found and k == "vox":
                for home in [
                    root / "huggingface",
                    Path.home() / ".cache/huggingface",
                    Path("E:/AI_Models/huggingface"),
                ]:
                    for p in (home / "hub/models--openbmb--VoxCPM2/snapshots").glob("*"):
                        if matches(k, p):
                            path, found = p, True
                            break
                    if found:
                        break
        reason = ""
        if not found:
            if path.exists():
                reason = "Hedef dolu. Mevcut dosyalar korunuyor."
            elif not windows():
                reason = "Windows x64 gerekli."
            elif free < need + 512 * 1024**2:
                reason = "Yeterli disk alanı yok."
        items.append(
            dict(
                id=k,
                title=title,
                found=found,
                path=str(path),
                free=free,
                volume=volume,
                need=need,
                size=size,
                blocked=reason,
                source=PINS[k][0][0].split("/")[2],
                register=k.startswith("qwen") and found and target == path,
            )
        )
    present = {i["id"] for i in items if i["found"]}
    rec = ["ffmpeg", "blender"]
    if not names and not present.intersection(("qwen4b", "qwen8b")):
        rec.append("qwen8b" if vram >= 8000 else "qwen4b")
    if has_comfy and plugin and vram >= 5800:
        if not any(k.startswith("wan22_ti2v") for k in present):
            rec.append("wan22_ti2v_5b_q5" if vram >= 8000 else "wan22_ti2v_5b_q4")
        rec.extend(["umt5_xxl_q4", "wan22_vae"])
    if voice:
        rec.append("vox")
    return dict(
        items=items,
        recommended=[i["id"] for i in items if i["id"] in rec and not i["found"] and not i["blocked"]],
        directors=names[:50],
        root=str(root),
        vram=vram,
        comfy=has_comfy,
        plugin=plugin,
        voice=voice,
        warning=warning,
    )


def fetch(row, p, offset, total):
    url, name, size, sha = row
    if p.is_symlink():
        raise Failure("Geçersiz geçici dosya.")
    pos = p.stat().st_size if p.exists() else 0
    if pos > size:
        p.unlink()
        pos = 0
    if pos < size:
        headers = {"Accept-Encoding": "identity"}
        if pos:
            headers["Range"] = f"bytes={pos}-"

        def require_https(req):
            if req.url.scheme != "https":
                raise Failure("Güvenli bağlantı gerekli.")

        with httpx.Client(
            timeout=45,
            verify=ssl.create_default_context(),
            trust_env=False,
            proxy=os.environ.get("HTTPS_PROXY"),
            follow_redirects=True,
            event_hooks={"request": [require_https]},
        ) as c:
            with c.stream("GET", url, headers=headers) as r:
                if r.status_code == 200:
                    pos = 0
                elif r.status_code != 206 or not r.headers.get("content-range", "").startswith(
                    f"bytes {pos}-"
                ):
                    raise Failure(f"İndirme başarısız (HTTP {r.status_code}).")
                with p.open("ab" if pos else "wb") as f:
                    for chunk in r.iter_bytes(1024**2):
                        check()
                        if f.tell() + len(chunk) > size:
                            raise Failure("Beklenmeyen boyut.")
                        f.write(chunk)
                        job(stage="İndiriliyor", percent=min(99, round(100 * (offset + f.tell()) / total, 1)))
    if p.stat().st_size != size:
        raise Failure("İndirme eksik. Tekrar deneyin.")
    job(stage="SHA-256 doğrulanıyor")
    h = hashlib.sha256()
    with p.open("rb") as f:
        while b := f.read(4 * 1024**2):
            check()
            h.update(b)
    if h.hexdigest() != sha:
        p.unlink()
        raise Failure("SHA-256 uyuşmadı. İndirilen dosya silindi.")


def extract(src, folder):
    with zipfile.ZipFile(src) as z:
        if sum(i.file_size for i in z.infolist()) > 2 * 1024**3 or len(z.infolist()) > 50000:
            raise Failure("Arşiv sınır dışında.")
        for e in z.infolist():
            check()
            x = PurePosixPath(e.filename)
            if (
                x.is_absolute()
                or ".." in x.parts
                or ":" in e.filename
                or chr(92) in e.filename
                or stat.S_ISLNK(e.external_attr >> 16)
            ):
                raise Failure("Arşiv yolu geçersiz.")
            if e.is_dir():
                continue
            out = folder.joinpath(*x.parts[1:])
            if not out.resolve().is_relative_to(folder.resolve()):
                raise Failure("Geçersiz dizin.")
            out.parent.mkdir(parents=True, exist_ok=True)
            with z.open(e) as f, out.open("xb") as g:
                shutil.copyfileobj(f, g, 1024**2)


def install(k, target):
    if target.exists():
        raise Failure("Hedef değişti. Yeniden tara.")
    cache = target.parent / (".vf-download-" + k)
    if cache.is_symlink() or cache.is_junction():
        raise Failure("Geçersiz dizin.")
    cache.mkdir(exist_ok=True, parents=True)
    offset = 0
    total = sum(r[2] for r in PINS[k])
    for r in PINS[k]:
        fetch(r, cache / (r[1] + ".part"), offset, total)
        offset += r[2]
    check()
    part = cache / (PINS[k][0][1] + ".part")
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        work = Path(tmp) / "files"
        if k in TOOLS:
            job(stage="Arşiv açılıyor")
            extract(part, work)
            if not ready_tool(k, [work / b for b in TOOLS[k]]):
                raise Failure("Sürüm kontrolü başarısız.")
            check()
            work.rename(target)
            part.unlink()
        elif k == "vox":
            work.mkdir()
            for r in PINS[k]:
                (cache / (r[1] + ".part")).rename(work / r[1])
            work.rename(target)
        else:
            part.rename(target)
    try:
        cache.rmdir()
    except OSError:
        pass


def run(ids, targets):
    try:
        actual = {i["id"]: i for i in scan()["items"]}
        for index, k in enumerate(ids, 1):
            check()
            job(title=LABELS[k], index=index, percent=0, stage="Kontrol ediliyor")
            i = actual[k]
            if i["found"]:
                continue
            p = dest(k, get_storage_root())
            if i["blocked"] or str(p) != targets[k] or disk(p.parent)[1] < i["need"] + 512 * 1024**2:
                raise Failure(i["blocked"] or "Disk veya hedef değişti. Yeniden tara.")
            install(k, p)
            if not (ready_tool(k, tools(k)) if k in TOOLS else matches(k, p)):
                raise Failure("Son kontrol başarısız.")
        from services.ai_providers.router_v7 import invalidate_model_scan_cache

        invalidate_model_scan_cache()
        job(status="done", stage="Kurulum tamamlandı", percent=100)
    except Cancelled:
        job(status="cancelled", stage="Durduruldu")
    except Failure as e:
        job(status="error", stage=str(e))
    except Exception as e:
        job(status="error", stage=f"İşlem başarısız ({type(e).__name__}). Bağlantıyı ve hedefi kontrol et.")


def start(ids, targets):
    with LOCK:
        if (
            not windows()
            or not ids
            or len(ids) != len(set(ids))
            or not set(ids) <= LABELS.keys()
            or set(targets) != set(ids)
        ):
            raise Failure("Windows x64 ve geçerli seçim gerekli.")
        if JOB.get("status") == "running":
            raise Failure("Bir kurulum zaten çalışıyor.")
        STOP.clear()
        state = job(
            id=uuid.uuid4().hex,
            status="running",
            title=LABELS[ids[0]],
            stage="Hazırlanıyor",
            percent=0,
            index=1,
            count=len(ids),
        )
        threading.Thread(target=run, args=(ids, targets), daemon=True).start()
        return state


def register(k):
    if k not in ("qwen4b", "qwen8b"):
        raise Failure("Geçersiz model.")
    p = dest(k, get_storage_root())
    if not matches(k, p):
        raise Failure("GGUF bulunamadı.")
    with p.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != PINS[k][0][3]:
            raise Failure("Dosya doğrulanamadı.")
    name = "user.VF-" + p.stem
    token = get_settings().lemonade_api_key
    try:
        with httpx.Client(
            base_url="http://127.0.0.1:13305/api/v1/",
            trust_env=False,
            timeout=45,
            headers={"Authorization": "Bearer " + token} if token else {},
        ) as c:

            def exists():
                return any(
                    i["id"] in (name, name[5:]) for i in c.get("models").raise_for_status().json()["data"]
                )

            if not exists():
                c.post(
                    "pull",
                    json=dict(
                        model_name=name,
                        recipe="llamacpp",
                        source="local_path",
                        checkpoint=str(p.resolve()),
                        labels=["chat"],
                    ),
                ).raise_for_status()
                if not exists():
                    raise Failure("Lemonade kaydı doğrulanamadı.")
    except (ValueError, httpx.HTTPError, KeyError) as e:
        raise Failure("Lemonade bağlantısını ve yerel GGUF desteğini kontrol et.") from e
    return {"id": name}
