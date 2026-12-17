"""Launch the built UI with an isolated SQLite database and simulated publishing."""
from pathlib import Path
import os
import secrets
import sys

def main():
    root = Path(__file__).resolve().parents[1]
    if not (root / "apps/studio/dist/index.html").is_file():
        raise SystemExit("Build apps/studio with npm ci and npm run build first.")
    state = root / ".dev-state"
    state.mkdir(exist_ok=True)
    for key in tuple(os.environ):
        if key.startswith("VF_"):
            os.environ.pop(key)
    os.environ.update(
        VF_APP_ROOT=str(root), VF_ENV_FILE=os.devnull,
        VF_DATABASE_URL="sqlite:///" + (state / "local.sqlite3").as_posix(),
        VF_MEDIA_ROOT=str(state / "media"), VF_LOCAL_API_TOKEN=secrets.token_urlsafe(32),
        VF_WORKER_HMAC_SECRET=secrets.token_urlsafe(32),
        VF_GLOBAL_PUBLISH_KILL_SWITCH="true", VF_PUBLISH_TRANSPORT="fake",
        VF_BLOCK_OUTBOUND_PUBLISH_NETWORK="true", VF_ALLOW_CLOUD_FALLBACK="false",
        VF_API_PORT="8787", VF_API_HOST="127.0.0.1",
    )
    os.chdir(root)
    sys.path[:0] = [str(root), str(root / "apps/control-api")]
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=8787, access_log=False, proxy_headers=False)

if __name__ == "__main__":
    main()
