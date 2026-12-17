from zipfile import ZipFile
import hashlib
import httpx
import pytest
from services.system_center import installer as svc


@pytest.fixture(autouse=True)
def reset(monkeypatch):
    monkeypatch.setattr(svc, "JOB", {"status": "idle"})
    svc.STOP.clear()
    yield
    svc.STOP.clear()


def test_catalog():
    assert svc.LABELS.keys() == svc.PINS.keys()
    for parts in svc.PINS.values():
        for url, name, size, h in parts:
            assert (
                url.startswith("https://") and url.endswith(name) and size > 0 and len(bytes.fromhex(h)) == 32
            )


def test_resume_and_hash(tmp_path, monkeypatch):
    content = b"fixture contents"
    target = tmp_path / "x.part"
    target.write_bytes(content[:4])
    rec = ["https://example.invalid/x", "x", len(content), hashlib.sha256(content).hexdigest()]

    def serve(req):
        assert req.headers["range"] == "bytes=4-"
        return httpx.Response(206, headers={"Content-Range": "bytes 4-15/16"}, content=content[4:])

    cls = httpx.Client
    monkeypatch.setattr(
        svc.httpx,
        "Client",
        lambda **kw: cls(transport=httpx.MockTransport(serve), base_url=kw.get("base_url", "")),
    )
    svc.fetch(rec, target, 0, len(content))
    assert target.read_bytes() == content
    with pytest.raises(svc.Failure):
        svc.fetch([*rec[:3], "0" * 64], target, 0, len(content))
    assert not target.exists()


def test_extract_and_interrupt(tmp_path):
    z = tmp_path / "tool.zip"
    with ZipFile(z, "w") as f:
        f.writestr("root/bin/tool.exe", "sample")
    svc.extract(z, tmp_path / "dir")
    assert (tmp_path / "dir/bin/tool.exe").read_text() == "sample"
    svc.STOP.set()
    with pytest.raises(svc.Cancelled):
        svc.extract(z, tmp_path / "other")


def test_queue_and_existing(monkeypatch, tmp_path):
    keys = ["qwen4b", "qwen8b"]
    paths = {k: str(svc.dest(k, tmp_path)) for k in keys}
    monkeypatch.setattr(svc, "windows", lambda: True)
    monkeypatch.setattr(svc, "get_storage_root", lambda: tmp_path)
    monkeypatch.setattr(
        svc, "disk", lambda _: ("z", 100 * svc.GIB) if hasattr(svc, "GIB") else ("z", 100 * 2**30)
    )
    monkeypatch.setattr(
        svc, "scan", lambda: dict(items=[dict(id=k, found=k == keys[0], need=100, blocked="") for k in keys])
    )
    mock = []
    monkeypatch.setattr(svc, "install", lambda k, p: mock.append(k))
    monkeypatch.setattr(svc, "matches", lambda k, p: True)
    svc.job(status="running")
    with pytest.raises(svc.Failure):
        svc.start(keys, paths)
    svc.run(keys, paths)
    assert mock == ["qwen8b"] and svc.job()["status"] == "done"


def test_disk_guard(monkeypatch, tmp_path):
    key = "qwen8b"
    monkeypatch.setattr(svc, "get_storage_root", lambda: tmp_path)
    monkeypatch.setattr(svc, "scan", lambda: dict(items=[dict(id=key, found=False, need=500, blocked="")]))
    monkeypatch.setattr(svc, "disk", lambda _: ("z", 0))
    monkeypatch.setattr(svc, "install", lambda *_: pytest.fail("disk budget exceeded"))
    svc.run([key], {key: str(svc.dest(key, tmp_path))})
    assert svc.job()["status"] == "error"


def test_requires_confirmation(monkeypatch):
    from routers import universal_v7 as api

    monkeypatch.setattr(svc, "start", lambda *_: pytest.fail("no confirmation"))
    with pytest.raises(api.APIException) as exc:
        api.component_install(api.ComponentPlan(ids=["ffmpeg"]))
    assert exc.value.status_code == 400


def test_register_lemonade(monkeypatch, tmp_path):
    monkeypatch.setattr(svc, "get_storage_root", lambda: tmp_path)
    content = b"model fixture"
    monkeypatch.setitem(
        svc.PINS,
        "qwen4b",
        [
            [
                "https://example.invalid/test.gguf",
                "test.gguf",
                len(content),
                hashlib.sha256(content).hexdigest(),
            ]
        ],
    )
    p = svc.dest("qwen4b", tmp_path)
    p.parent.mkdir()
    p.write_bytes(content)
    seen = []

    def serve(req):
        assert req.url.host == "127.0.0.1"
        if req.method == "POST":
            seen.append(req.content)
            return httpx.Response(200, json={})
        return httpx.Response(200, json={"data": [{"id": "user.VF-test"}] if seen else []})

    cls = httpx.Client
    monkeypatch.setattr(
        svc.httpx,
        "Client",
        lambda **kw: cls(transport=httpx.MockTransport(serve), base_url=kw.get("base_url", "")),
    )
    assert svc.register("qwen4b") == svc.register("qwen4b") == {"id": "user.VF-test"}
    assert len(seen) == 1 and b"local_path" in seen[0]
