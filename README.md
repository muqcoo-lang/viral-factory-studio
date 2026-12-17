# Viral Factory AI Studio

[Türkçe](README.tr.md) · [Local setup](#run-the-source-preview) · [Checks](#checks) · [Known limits](docs/STATUS.md) · [Contributing](CONTRIBUTING.md)

**7.0 source preview** · Windows desktop target · React + FastAPI + .NET 8

Viral Factory AI Studio brings scripts, storyboards, narration, render queues and review into a single workspace for short videos. Start with a topic, choose a visual style, edit the draft and review the result before exporting. The interface is primarily Turkish.

### What you can explore

| Stage | Implementation | Where to look |
| --- | --- | --- |
| Draft | Manual scripts, story and cartoon rooms, editable dialogue | [Research rooms](services/research_rooms) |
| Resource planning | Hardware checks, single-slot heavy jobs, model selection | [Orchestrator](services/orchestrator) |
| Visuals | 2D, 3D and realistic style presets, Wan 2.2 and Blender adapters | [Engines](engines) |
| Narration | Turkish text normalization, speaker assignment, subtitle timing | [Voice services](services/voice) |
| Review | Job status, QC reports, local drafts, optional platform integrations | [API](apps/control-api) |

A local interface can still initiate network requests. Trend sources, remote AI providers, Telegram and publishing need separate review and configuration. The preview launcher sets simulated publishing, blocks outbound publishing by configuration and disables automatic cloud fallback. It does not isolate all network traffic. Use sample data and leave external accounts disconnected for initial testing.

## Run the source preview

Use a fresh checkout, Python 3.12, Node.js 24 with npm and at least 10 GiB of free working space. Windows PowerShell, from the repository root:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
npm --prefix apps/studio ci
npm --prefix apps/studio run build
.\.venv\Scripts\python.exe scripts/dev_local.py
```

Open [the studio](http://127.0.0.1:8787/) or [its health endpoint](http://127.0.0.1:8787/api/v1/health). Stop with Ctrl+C. The launcher uses a local SQLite database and media under `.dev-state/` plus runtime files under `data/`. It ignores VF environment overrides and the project's .env file. Keep both directories private.

To explore without downloading models, open a draft, inspect the available styles and edit a scene manually. Full rendering may require FFmpeg, model weights, compatible GPU drivers, a local inference server or Blender. The project does not bundle those tools. A healthy API does not confirm rendering readiness.

## Checks

```powershell
.\.venv\Scripts\python.exe scripts/check_preview.py
npm --prefix apps/studio test -- --maxWorkers=2 --minWorkers=1
```

The portable tests use temporary state. Other suites may need a disposable Windows host, models, media fixtures or a separate database. Keep production accounts disconnected. See [verification scope](docs/STATUS.md) and [security policy](SECURITY.md).

## Distribution

Review [third-party notices](THIRD_PARTY_NOTICES.txt) and the actual license files for the runtimes and model weights you choose. This preview has no signed installer. Project licensing is governed by the root LICENSE file when present. If absent, obtain permission from the copyright holders before redistribution.

## Windows component manager

Open **AI Motorları & Ayarlar → Kurulum Merkezi**. Review the proposed files, disk space and destinations before starting a download. Model weights require separate inference engines. See the [Turkish setup guide](docs/INSTALLER.md).
