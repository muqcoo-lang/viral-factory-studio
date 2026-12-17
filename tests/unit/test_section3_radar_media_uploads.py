"""Section 3 TDD Suite: Redirect-SSRF Guard, Radar 5 Sub-Scores/Dedupe/Review/Auto-Gate,
Final AAC <= -1.0 dBTP Loudness Headroom, Manual Upload Edge Cases (Corrupt/FakeExt/Oversize/Silent/VFR),
ZIP Source List + SHA256 Verification, Mariana 6-Shot Diversity & Mobile-Safe A/B Cards.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import httpx
import numpy as np
import pytest
import soundfile as sf

from vf_core.config import get_settings
from vf_core.db import db_session
from vf_core.security import sha256_file


def test_redirect_ssrf_to_loopback_is_blocked():
    """Sec 3 / Sec 5: HTTP 302 redirect from allowed domain -> http://127.0.0.1 MUST be rejected."""
    from services.trends.adapters import safe_https_get

    visited: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        visited.append(str(request.url))
        if request.url.host == "www.nasa.gov":
            return httpx.Response(302, headers={"Location": "http://127.0.0.1:8787/api/v1/system/settings"})
        return httpx.Response(200, text="SECRET_LEAK")

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport, follow_redirects=False) as client:
        with pytest.raises(ValueError):
            safe_https_get("https://www.nasa.gov/rss/dyn/breaking_news.rss", client=client)
    assert all("127.0.0.1" not in u for u in visited), f"SSRF redirect reached loopback! {visited}"


def test_radar_5_subscores_dedupe_confidence_review_and_auto_gate():
    """Sec 3: 5 explainable sub-scores, cross-source dedupe, low confidence on 1 snapshot, review flags, auto threshold."""
    from services.trends.adapters import RawTrendItem
    from services.trends.engine import TrendRadarService

    svc = TrendRadarService()
    now = datetime.now(UTC)
    items = [
        RawTrendItem(
            source_key="nasa_breaking_rss",
            source_name="NASA Breaking News RSS",
            source_type="LIVE_RSS",
            title="James Webb Teleskobu Yeni Ötegezegen Atmosferi Buldu",
            region="GLOBAL",
            language="tr",
            category="science",
            url="https://www.nasa.gov/jwst-exoplanet",
            summary="NASA resmi gözlemi.",
            metric_label="rank",
            metric_value=50000.0,
            published_at_utc=now.isoformat(),
        ),
        # Near-duplicate from second source
        RawTrendItem(
            source_key="sciencedaily_top_rss",
            source_name="ScienceDaily Top Science RSS",
            source_type="LIVE_RSS",
            title="James Webb Teleskobu Yeni Ötegezegen Atmosferi Buldu!",
            region="GLOBAL",
            language="tr",
            category="science",
            url="https://www.sciencedaily.com/jwst-exoplanet",
            summary="İkinci kaynak teyidi.",
            metric_label="rank",
            metric_value=48000.0,
            published_at_utc=now.isoformat(),
        ),
        # Unverified rumor / ambiguous license -> MUST flag needs_manual_review & block auto selection
        RawTrendItem(
            source_key="manual_csv_import",
            source_name="Manuel İçe Aktarım",
            source_type="MANUAL_IMPORT",
            title="Söylenti: İddia edilen gizli telifli klip sızdı",
            region="TR",
            language="tr",
            category="rumor",
            url="https://example.com/rumor",
            summary="Doğrulanmamış iddia ve belirsiz telif hakkı.",
            metric_label="rank",
            metric_value=90000.0,
            published_at_utc=now.isoformat(),
        ),
    ]

    with db_session() as db:
        upserted = svc._upsert_candidates(db, items, key_hits={}, now_utc=now)
        db.commit()
        # Near-duplicate merged -> 2 distinct candidates instead of 3!
        assert len(upserted) == 2

        jwst = next(c for c in upserted if "James Webb" in c["title"])
        bd = jwst["score_breakdown"]
        for k in ("freshness", "velocity", "channel_fit", "saturation", "source_trust"):
            assert k in bd, f"Missing explainable sub-score '{k}'"
        # First observation with no multi-snapshot history must lower confidence honestly
        assert jwst["confidence"] <= 0.58

        rumor = next(c for c in upserted if "Söylenti" in c["title"])
        assert rumor["needs_manual_review"] is True
        assert len(rumor["risk_flags"]) >= 1

        # Auto selector must NEVER select manual_review candidates or candidates below threshold
        auto_picks = svc.select_eligible_for_auto(db, min_score=50.0, min_confidence=0.40)
        assert all(not p["needs_manual_review"] for p in auto_picks)

        # Cached list endpoint must explicitly disclose is_cached=True and include sample_count & source_url
        listed = svc.list_candidates(db)
        assert listed["is_cached"] is True
        assert all("sample_count" in s and "source_url" in s for s in listed["sources"])


def test_audio_mixer_final_aac_true_peak_under_minus_1_dbtp():
    """P3 #7 / Sec 4: Final encoded AAC inside MP4 must hit -14 ± 1 LUFS and strictly <= -1.0 dBTP."""
    from engines.audio.mixer import measure_ebur128_loudness, mix_audio_stems

    cfg = get_settings()
    tmp = Path(tempfile.mkdtemp(prefix="vf_audio_tp_"))
    sr = 48000
    t = np.linspace(0, 5.0, sr * 5, endpoint=False)
    # Hot speech-like bursts + loud background music
    narr = (0.88 * np.sin(2 * np.pi * 220 * t) * (np.sin(2 * np.pi * 1.5 * t) > -0.2)).astype(np.float32)
    music = (0.75 * np.sin(2 * np.pi * 110 * t) + 0.35 * np.sin(2 * np.pi * 330 * t)).astype(np.float32)
    narr_wav = tmp / "narr.wav"
    mus_wav = tmp / "music.wav"
    mixed_wav = tmp / "mixed.wav"
    aac_mp4 = tmp / "final_aac.mp4"
    sf.write(narr_wav, narr, sr)
    sf.write(mus_wav, music, sr)

    res = mix_audio_stems(mus_wav, mixed_wav, duration_sec=5.0, narration_wav=narr_wav)
    assert res.loudness.true_peak_dbfs is not None and res.loudness.true_peak_dbfs <= -1.0
    assert res.loudness.passed_ceiling is True

    # Encode to final AAC 192k MP4 and re-measure AAC true peak!
    subprocess.run(
        [
            str(cfg.resolved_ffmpeg_bin), "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=0x0a0b0f:s=360x640:d=5:r=30",
            "-i", str(mixed_wav),
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-shortest", str(aac_mp4),
        ],
        check=True,
    )
    aac_metrics = measure_ebur128_loudness(aac_mp4)
    assert aac_metrics.integrated_lufs is not None and -15.5 <= aac_metrics.integrated_lufs <= -12.5
    assert aac_metrics.true_peak_dbfs is not None and aac_metrics.true_peak_dbfs <= -1.0, (
        f"AAC true peak exceeded -1.0 dBTP: {aac_metrics.true_peak_dbfs}"
    )


def test_manual_upload_edge_cases_and_zip_manifest_with_sources():
    """Sec 3: Corrupt, fake extension, oversized, silent, and VFR uploads + original preservation + ZIP sources_list."""
    from services.media.uploader import ManualUploadError, import_manual_video

    cfg = get_settings()
    ffmpeg = str(cfg.resolved_ffmpeg_bin)
    tmp = Path(tempfile.mkdtemp(prefix="vf_upl_edge_"))

    # 1. Corrupt binary
    corrupt = tmp / "corrupt.mp4"
    corrupt.write_bytes(b"\x00\x01\x02not_a_real_mp4_at_all" * 50)
    # 2. Fake extension (.txt renamed to .mp4)
    fake_ext = tmp / "fake_script.mp4"
    fake_ext.write_text("Merhaba bu bir metin dosyasidir, video degildir.", encoding="utf-8")
    # 3. Silent video (no audio track)
    silent_vid = tmp / "silent.mp4"
    subprocess.run(
        [ffmpeg, "-y", "-f", "lavfi", "-i", "testsrc=size=360x640:rate=30:duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(silent_vid)],
        check=True, capture_output=True,
    )
    silent_sha = sha256_file(silent_vid)

    # 4. VFR-like mismatched timebase video
    vfr_vid = tmp / "vfr_test.mkv"
    subprocess.run(
        [
            ffmpeg, "-y", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25:duration=2",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-vf", "setpts=PTS+0.02*sin(N)/TB",
            "-fps_mode", "vfr", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(vfr_vid),
        ],
        check=True, capture_output=True,
    )

    with db_session() as db:
        with pytest.raises(ManualUploadError):
            import_manual_video(db, source_file_path=corrupt, original_filename="corrupt.mp4", title="Corrupt")

        with pytest.raises(ManualUploadError):
            import_manual_video(db, source_file_path=fake_ext, original_filename="fake_script.mp4", title="FakeExt")

        with pytest.raises(ManualUploadError):
            import_manual_video(db, source_file_path=silent_vid, original_filename="huge.mp4", title="Oversize", max_upload_bytes=512)

        res_silent = import_manual_video(
            db, source_file_path=silent_vid, original_filename="silent.mp4", title="Sessiz Sentetik Video"
        )
        assert any("ses" in w.lower() for w in res_silent["warnings"])
        # Original source file preserved untouched!
        orig_preserved = Path(res_silent["preserved_source_path"])
        assert orig_preserved.is_file() and sha256_file(orig_preserved) == silent_sha

        # ZIP integrity & sources_list.json check
        zp = Path(res_silent["bundle"]["export_zip_path"])
        with zipfile.ZipFile(zp, "r") as zf:
            names = set(zf.namelist())
            assert "sources_list.json" in names
            assert "SHA256_MANIFEST.json" in names
            manifest = json.loads(zf.read("SHA256_MANIFEST.json").decode("utf-8"))
            assert "master.mp4" in manifest and "sources_list.json" in manifest

        res_vfr = import_manual_video(
            db, source_file_path=vfr_vid, original_filename="vfr_test.mkv", title="VFR Sentetik Video", transcode_vertical=True
        )
        assert res_vfr["probe"]["width"] == 1080 and res_vfr["probe"]["height"] == 1920
        assert Path(res_vfr["preserved_source_path"]).is_file()


def test_mariana_6_unique_environments_and_mobile_safe_ab_cards():
    """P3 #7 / Sec 3: Mariana has 6 unique 3D environments (no repeated sub/cabin); A/B cards clear Shorts right rail."""
    from engines.blender.story_renderer import _create_story_overlay_png, compute_choice_card_bounds
    from services.media.unified_cinema import build_single_viral_spec

    spec = build_single_viral_spec()
    envs = [s["environment_key"] for s in spec["shots"]]
    assert len(envs) == 6
    assert len(set(envs)) == 6, f"Repeated environments in Mariana single spec: {envs}"
    assert "ocean_predator_alarm" in envs
    assert "ocean_trench_ascent" in envs

    bounds = compute_choice_card_bounds(1080, 1920)
    # Right edge must stay clear of Shorts/Reels/TikTok right-side buttons (x <= 868px on 1080px!)
    assert bounds["safe_r"] <= 868, f"A/B card overlaps right platform buttons: {bounds}"
    # Bottom of Card B must stay well above subtitle band (y <= 1120px on 1920px!)
    assert bounds["card_b_bottom"] <= 1120, f"A/B card overlaps bottom captions: {bounds}"
    assert bounds["head_font_px"] >= 46
    assert bounds["sub_font_px"] >= 30

    tmp = Path(tempfile.mkdtemp(prefix="vf_ab_card_"))
    png = _create_story_overlay_png(
        tmp / "ab.png",
        width=1080,
        height=1920,
        diegetic_label="YORUMDA SEÇ: A / B",
        choice_a={"short_label": "Verici Odasına Gir", "description": "Kilitli çelik kapıyı aç"},
        choice_b={"short_label": "Deniz'e Ulaş", "description": "Acil hattan gerçeği sor"},
        is_choice_shot=True,
    )
    assert png is not None and png.is_file()


def test_story_shot_version_diff_and_continuity_ledger_to_ep2():
    """Sec 3: Shot PATCH records before/after diff & version history; continuity ledger tracks characters/costumes/lighting and links Ep2 branch."""
    import uuid
    from routers.story_voice import ShotUpdateRequest, api_update_shot
    from services.story.engine import StoryEngineService
    from vf_core.db import db_session
    from vf_core.models import StoryShot

    svc = StoryEngineService()
    with db_session() as db:
        series, ep1 = svc.ensure_pilot_kayip_frekans(db, actor="audit_test")
        db.commit()

        # 1. Continuity ledger on Episode 1
        cont1 = svc.check_episode_continuity(db, ep1.id)
        assert cont1.passed is True
        ledger = cont1.continuity_ledger
        assert ledger["episode_number"] == 1
        assert "ece_karahan" in ledger["characters"]
        assert ledger["characters"]["ece_karahan"]["outfit"] == "teal_expedition_parka"
        assert ledger["unique_environments_count"] >= 4
        assert len(ledger["lighting_by_scene"]) >= 3

        # 2. Shot edit records structured before/after diff & increments version
        first_shot = db.query(StoryShot).filter(StoryShot.episode_id == ep1.id).order_by(StoryShot.shot_index.asc()).first()
        assert first_shot is not None
        orig_text = (first_shot.render_settings_json or {}).get("dialogue_text", "")
        orig_emotion = (first_shot.render_settings_json or {}).get("emotion", "calm_mystery")
        orig_speed = (first_shot.render_settings_json or {}).get("speed")
        target_speed = 1.09 if orig_speed == 1.05 else 1.05
        try:
            upd = api_update_shot(
                episode_id=ep1.id,
                shot_id=first_shot.shot_id,
                body=ShotUpdateRequest(
                    dialogue_text="Kar fırtınası istasyonu kopardı; telsiz kendi kendine açıldı.",
                    emotion="gerilim",
                    speed=target_speed,
                    pause_ms=350,
                ),
                actor="audit_test",
                db=db,
            )
            assert upd["updated"] is True
            assert upd["version"] >= 2
            assert upd["diff"]["dialogue_text"]["before"] == orig_text
            assert upd["diff"]["emotion"]["after"] == "gerilim"
            assert upd["diff"]["speed"]["after"] == target_speed
            assert len(upd["version_history"]) >= 1
        finally:
            # Restore original fields so pilot seed remains clean
            api_update_shot(
                episode_id=ep1.id,
                shot_id=first_shot.shot_id,
                body=ShotUpdateRequest(dialogue_text=orig_text, emotion=orig_emotion, speed=orig_speed or 1.0),
                actor="audit_test",
                db=db,
            )

        # 3. Record votes & close voting -> Ep2 linked via parent_episode_id & idempotent re-close
        # Use a dedicated isolated branch test or inspect Ep2
        if ep1.voting_status != "branch_locked":
            svc.open_voting(db, ep1.id, window_hours=24, actor="audit_test")
            svc.record_vote(
                db,
                episode_id=ep1.id,
                platform="manual",
                voter_external_id=f"voter_{uuid.uuid4().hex[:8]}",
                raw_comment="A - Verici odasına gir",
                is_simulation=False,
            )
        ep_locked, ep2, _created = svc.close_voting_and_lock_branch(db, ep1.id, include_simulation=False, actor="audit_test")
        ep_locked2, ep2_again, created_again = svc.close_voting_and_lock_branch(db, ep1.id, include_simulation=False, actor="audit_test")
        db.commit()

        assert ep_locked.voting_status == "branch_locked"
        assert ep2.parent_episode_id == ep1.id
        assert ep2.id == ep2_again.id
        assert created_again is False
        cont2 = svc.check_episode_continuity(db, ep2.id)
        assert cont2.passed is True
        assert cont2.continuity_ledger["parent_episode_id"] == ep1.id
        assert cont2.continuity_ledger["episode_number"] == 2
