"""Section 5 Tests: Hardened Windows Launcher (PS1 + .NET EXE), System Center Mocked Installer (Download/Resume/SHA256/Rollback/Zip-Slip), and Honest Signing Gate."""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import socketserver
import subprocess
import tempfile
import threading
import zipfile
from pathlib import Path

import pytest


class _ThreadedTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def _start_local_http(handler_cls):
    srv = _ThreadedTCPServer(("127.0.0.1", 0), handler_cls)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port


def test_windows_launcher_health_version_port_busy_missing_edge_turkish_space_path_mutex_timeout():
    """Sec 5: Tests launch_studio.ps1 and compiled ViralFactoryStudio.exe across all 6 Windows launcher failure & success scenarios."""
    dev = Path(__file__).resolve().parents[2]
    ps_launcher = dev / "scripts" / "launch_studio.ps1"
    exe_path = dev / "apps" / "desktop-win" / "ViralFactoryStudio" / "bin" / "Release" / "net8.0-windows" / "ViralFactoryStudio.exe"
    assert ps_launcher.is_file()

    # 1. Mock healthy VF 7.0.0 server
    class HealthyHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"status": "healthy", "version": "7.0.0", "ready": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    # 2. Mock foreign/wrong-version server (port-busy conflict!)
    class ForeignHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"status": "ok", "version": "1.0.0-foreign"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    srv_ok, port_ok = _start_local_http(HealthyHandler)
    srv_bad, port_bad = _start_local_http(ForeignHandler)

    # Pick an unused port for timeout test
    with socketserver.TCPServer(("127.0.0.1", 0), HealthyHandler) as s_tmp:
        port_dead = s_tmp.server_address[1]

    tmp_base = Path(tempfile.mkdtemp(prefix="vf_launch_"))
    # Path with BOTH spaces AND Turkish Unicode characters!
    tr_space_root = tmp_base / "Türkçe Kullanıcı" / "Viral Factory Boşluklu Yol"
    diag_dir = tmp_base / "Türkçe Tanı Çıktısı"
    fake_edge = tmp_base / "msedge_stub.exe"
    fake_edge.write_bytes(b"stub")

    try:
        def _run_ps(*extra_args: str) -> tuple[int, dict]:
            cmd = [
                "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", str(ps_launcher),
                "-AppRoot", str(tr_space_root),
                "-DiagnosticsDir", str(diag_dir),
                "-SkipStart",
                "-NoWindow",
                "-DiagnosticJson",
                *extra_args,
            ]
            p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25)
            lines = [ln.strip() for ln in p.stdout.splitlines() if ln.strip().startswith("{")]
            parsed = json.loads(lines[-1]) if lines else {"raw": p.stdout, "stderr": p.stderr}
            return p.returncode, parsed

        # A. Happy path: healthy 7.0.0 + spaces & Turkish path!
        rc_ok, out_ok = _run_ps("-ApiPort", str(port_ok), "-EdgePathOverride", str(fake_edge), "-MutexName", f"Local\\VF_Test_OK_{os.getpid()}")
        assert rc_ok == 0 and out_ok["status"] == "LAUNCHED"
        assert "Türkçe Kullanıcı" in out_ok["profile_dir"]
        assert Path(out_ok["profile_dir"]).is_dir()

        # B. Port-busy with foreign service -> MUST NOT launch UI; generates offline diagnostics HTML!
        rc_busy, out_busy = _run_ps("-ApiPort", str(port_bad), "-EdgePathOverride", str(fake_edge), "-MutexName", f"Local\\VF_Test_BUSY_{os.getpid()}")
        assert rc_busy == 3 and out_busy["status"] == "PORT_BUSY_FOREIGN_SERVICE"
        assert Path(out_busy["diagnostics_html"]).is_file()
        assert "PORT_BUSY_FOREIGN_SERVICE" in Path(out_busy["diagnostics_html"]).read_text(encoding="utf-8")

        # C. Timeout -> offline diagnostics screen
        rc_to, out_to = _run_ps("-ApiPort", str(port_dead), "-TimeoutSec", "1", "-EdgePathOverride", str(fake_edge), "-MutexName", f"Local\\VF_Test_TO_{os.getpid()}")
        assert rc_to == 2 and out_to["status"] == "STARTUP_TIMEOUT"
        assert Path(out_to["diagnostics_html"]).is_file()

        # D. Missing Edge -> explicit EDGE_MISSING + diagnostics HTML
        rc_edge, out_edge = _run_ps("-ApiPort", str(port_ok), "-EdgePathOverride", "__MISSING__", "-MutexName", f"Local\\VF_Test_EDGE_{os.getpid()}")
        assert rc_edge == 4 and out_edge["status"] == "EDGE_MISSING"
        assert Path(out_edge["diagnostics_html"]).is_file()

        # E. Second-instance mutex detection!
        mutex_name = f"Local\\VF_Test_MUTEX_{os.getpid()}"
        holder = subprocess.Popen(
            [
                "powershell.exe", "-NoProfile", "-Command",
                f"$c=$false; $m=New-Object System.Threading.Mutex($true,'{mutex_name}',[ref]$c); Write-Output 'HELD'; Start-Sleep -Seconds 6; $m.ReleaseMutex(); $m.Dispose()",
            ],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            assert holder.stdout is not None
            assert holder.stdout.readline().strip() == "HELD"
            rc_dup, out_dup = _run_ps("-ApiPort", str(port_ok), "-EdgePathOverride", str(fake_edge), "-MutexName", mutex_name)
            assert rc_dup == 10 and out_dup["status"] == "SECOND_INSTANCE_DETECTED"
        finally:
            holder.terminate()
            holder.wait(timeout=5)

        # F. Compiled .NET ViralFactoryStudio.exe --check-health-only real verification
        if exe_path.is_file():
            p_exe_ok = subprocess.run([str(exe_path), "--check-health-only", "--port", str(port_ok)], capture_output=True, text=True, timeout=15)
            assert p_exe_ok.returncode == 0 and "HealthyExpectedVersion" in p_exe_ok.stdout
            p_exe_bad = subprocess.run([str(exe_path), "--check-health-only", "--port", str(port_bad)], capture_output=True, text=True, timeout=15)
            assert p_exe_bad.returncode == 3 and "PortBusyForeignService" in p_exe_bad.stdout
            p_exe_dead = subprocess.run([str(exe_path), "--check-health-only", "--port", str(port_dead)], capture_output=True, text=True, timeout=15)
            assert p_exe_dead.returncode == 2 and "OfflineOrTimeout" in p_exe_dead.stdout
    finally:
        srv_ok.shutdown()
        srv_bad.shutdown()


def test_system_center_scan_and_mocked_installer_download_resume_sha256_zipslip_rollback():
    """Sec 5: System Center measures all hardware/deps; mocked installer tests consent, Range resume, SHA-256 rollback, and Zip-Slip defense."""
    from services.system_center.scanner import download_verify_resume_and_stage_component, scan_hardware_and_dependencies
    from vf_core.db import db_session
    from vf_core.security import SecurityError

    # 1. Read-only hardware & dependency scan exposes size, license, source_url, required_privilege
    with db_session() as db:
        scan = scan_hardware_and_dependencies(db)
        assert scan["read_only_scan"] is True
        hw = scan["hardware"]
        assert hw["cpu_cores_logical"] > 0
        assert hw["ram_total_gb"] > 0
        assert hw["disk_free_gb"] >= 0
        assert "gpu" in hw
        for c in scan["components"]:
            assert "license_name" in c and c["license_name"]
            assert "download_size_mb" in c
            assert "source_url" in c
            assert "required_privilege" in c

    # 2. Prepare synthetic valid ZIP & evil Zip-Slip ZIP served by mocked local HTTP Range server
    tmp = Path(tempfile.mkdtemp(prefix="vf_sys_inst_"))
    good_zip = tmp / "good_pkg.zip"
    with zipfile.ZipFile(good_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("bin/tool_v2.txt", "V2_PAYLOAD_" * 4000)
    good_bytes = good_zip.read_bytes()
    good_sha = hashlib.sha256(good_bytes).hexdigest()

    evil_zip = tmp / "evil_zipslip.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../../escaped_pwn.txt", "MALICIOUS_ESCAPE")
    evil_bytes = evil_zip.read_bytes()
    evil_sha = hashlib.sha256(evil_bytes).hexdigest()

    class MockPackageHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            data = good_bytes if self.path == "/good.zip" else evil_bytes
            rng = self.headers.get("Range", "")
            if rng.startswith("bytes="):
                start = int(rng.split("=")[1].split("-")[0])
                chunk = data[start:]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{len(data)-1}/{len(data)}")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk)
            else:
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        def log_message(self, *args):
            pass

    srv, port = _start_local_http(MockPackageHandler)
    staging = tmp / "staging"
    target = tmp / "installed_comp"
    target.mkdir(parents=True, exist_ok=True)
    (target / "old_v1.txt").write_text("KEEP_ON_ROLLBACK", encoding="utf-8")

    try:
        # A. Without user confirmation -> rejected!
        with pytest.raises(PermissionError):
            download_verify_resume_and_stage_component(
                component_key="demo_tool",
                download_url=f"http://127.0.0.1:{port}/good.zip",
                expected_sha256=good_sha,
                target_dir=target,
                staging_dir=staging,
                user_confirmed=False,
                allow_loopback_mock=True,
            )

        # B. SHA-256 mismatch -> rejected & existing v1 preserved untouched!
        with pytest.raises(SecurityError):
            download_verify_resume_and_stage_component(
                component_key="demo_tool",
                download_url=f"http://127.0.0.1:{port}/good.zip",
                expected_sha256="0" * 64,
                target_dir=target,
                staging_dir=staging,
                user_confirmed=True,
                allow_loopback_mock=True,
            )
        assert (target / "old_v1.txt").read_text(encoding="utf-8") == "KEEP_ON_ROLLBACK"

        # C. Zip-Slip attack -> rejected & existing v1 preserved untouched (rollback)!
        with pytest.raises(SecurityError):
            download_verify_resume_and_stage_component(
                component_key="demo_evil",
                download_url=f"http://127.0.0.1:{port}/evil.zip",
                expected_sha256=evil_sha,
                target_dir=target,
                staging_dir=staging,
                user_confirmed=True,
                allow_loopback_mock=True,
            )
        assert (target / "old_v1.txt").read_text(encoding="utf-8") == "KEEP_ON_ROLLBACK"
        assert not (tmp / "escaped_pwn.txt").exists()

        # D. HTTP Range resume from partial .part file + verified SHA-256 install!
        staging.mkdir(parents=True, exist_ok=True)
        half = len(good_bytes) // 2
        (staging / "demo_tool.pkg.part").write_bytes(good_bytes[:half])
        res = download_verify_resume_and_stage_component(
            component_key="demo_tool",
            download_url=f"http://127.0.0.1:{port}/good.zip",
            expected_sha256=good_sha,
            target_dir=target,
            staging_dir=staging,
            user_confirmed=True,
            allow_loopback_mock=True,
        )
        assert res["ok"] is True
        assert res["resumed"] is True
        assert res["resumed_from_bytes"] == half
        assert (target / "bin" / "tool_v2.txt").is_file()
    finally:
        srv.shutdown()


def test_honest_unsigned_commercial_gate_and_signing_script_verify():
    """Sec 5: Unsigned build MUST honestly report commercial_ready=False and signing_status!=SIGNED."""
    from routers.creator_studio_3 import api_licenses_summary

    summary = api_licenses_summary(_actor="local_studio_user")
    assert summary["commercial_ready"] is False, "Unsigned build must NEVER report commercial_ready=True!"
    assert summary["signing_status"].startswith("UNSIGNED")
    assert len(summary["blocking_reasons"]) >= 1
    assert summary["n8n_bundled_in_commercial_exe"] is False

    # Verify sign_release.ps1 fails cleanly (never fakes a signature) when invoked with -VerifyOnly on an unsigned EXE
    dev = Path(__file__).resolve().parents[2]
    sign_script = dev / "scripts" / "sign_release.ps1"
    exe_path = dev / "apps" / "desktop-win" / "ViralFactoryStudio" / "bin" / "Release" / "net8.0-windows" / "ViralFactoryStudio.exe"
    assert sign_script.is_file()
    if exe_path.is_file():
        p = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(sign_script), "-VerifyOnly", "-TargetFiles", str(exe_path)],
            capture_output=True, text=True, timeout=15,
        )
        assert p.returncode == 2
        assert '"NotSigned"' in p.stdout
