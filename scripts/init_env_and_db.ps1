<#
.SYNOPSIS
  Idempotent initialization of local .env secrets, Windows DPAPI vault, PostgreSQL 17 cluster,
  Alembic 27-table schema migration, and baseline database seeding.
#>
[CmdletBinding()]
param(
  [string]$AppRoot = "$env:LOCALAPPDATA\ViralFactoryAI"
)

$ErrorActionPreference = 'Stop'

function New-RandomHex([int]$Bytes = 32) {
  $buf = New-Object byte[] $Bytes
  $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
  $rng.GetBytes($buf)
  $rng.Dispose()
  return ([System.BitConverter]::ToString($buf) -replace '-', '').ToLower()
}

function Protect-FileAcl([string]$Path) {
  if (Test-Path $Path) {
    $acl = Get-Acl $Path
    $acl.SetAccessRuleProtection($true, $false)
    $user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    $rule = New-Object System.Security.AccessControl.FileSystemAccessRule($user, "FullControl", "Allow")
    $acl.SetAccessRule($rule)
    Set-Acl -Path $Path -AclObject $acl
  }
}

$envPath = Join-Path $AppRoot ".env"
$dataDir = Join-Path $AppRoot "data"
$pgData = Join-Path $dataDir "db\pgdata"
$pgBin = Join-Path $AppRoot "runtime\pgsql\bin"
$pyExe = Join-Path $AppRoot "runtime\venv\Scripts\python.exe"
$logsDir = Join-Path $dataDir "logs"
New-Item -ItemType Directory -Path $logsDir, (Join-Path $dataDir "secrets"), (Join-Path $dataDir "backups"), (Join-Path $dataDir "n8n") -Force | Out-Null

# 1. Generate .env if missing (preserve existing user values on re-run)
if (-not (Test-Path $envPath)) {
  $apiToken = New-RandomHex 32
  $hmacSecret = New-RandomHex 32
  $pgPass = New-RandomHex 20
  $n8nEncKey = New-RandomHex 24
  $n8nApiKey = New-RandomHex 24
  $n8nWebhookSecret = New-RandomHex 24

  $envContent = @"
VF_ENV=production
VF_APP_ROOT=$AppRoot
VF_MEDIA_ROOT=$AppRoot\media
VF_TIMEZONE=Europe/Istanbul

VF_API_HOST=127.0.0.1
VF_API_PORT=8787
VF_STUDIO_ORIGIN=http://127.0.0.1:8787

VF_LOCAL_API_TOKEN=$apiToken
VF_WORKER_HMAC_SECRET=$hmacSecret
VF_SECRETS_KEY_REF=dpapi:viralfactory-master

VF_PG_HOST=127.0.0.1
VF_PG_PORT=5435
VF_PG_DB=viralfactory
VF_PG_USER=viralfactory
VF_PG_PASSWORD=$pgPass
VF_DATABASE_URL=postgresql+psycopg://viralfactory:$pgPass@127.0.0.1:5435/viralfactory

VF_N8N_URL=http://127.0.0.1:5678
VF_N8N_API_KEY=$n8nApiKey
VF_N8N_ENCRYPTION_KEY=$n8nEncKey
VF_N8N_WEBHOOK_SECRET=$n8nWebhookSecret

VF_LEMONADE_BASE_URL=http://127.0.0.1:13305/v1
VF_LEMONADE_API_URL=http://127.0.0.1:13305/api/v1
VF_LEMONADE_API_KEY=
VF_LEMONADE_DEFAULT_MODEL=Qwen3-Coder-30B-A3B-Instruct-GGUF
VF_LEMONADE_VISION_MODEL=
VF_ALLOW_CLOUD_FALLBACK=false

VF_BLENDER_BIN=$AppRoot\runtime\blender\blender.exe
VF_FFMPEG_BIN=$AppRoot\runtime\ffmpeg\bin\ffmpeg.exe
VF_FFPROBE_BIN=$AppRoot\runtime\ffmpeg\bin\ffprobe.exe
VF_COMFYUI_URL=

VF_GPU_MAX_VRAM_MB=7400
VF_GPU_MAX_TEMP_C=83
VF_MIN_FREE_DISK_GB=10

VF_GLOBAL_PUBLISH_KILL_SWITCH=true
VF_DEFAULT_PUBLISH_MODE=LOCAL_DRAFT

VF_YOUTUBE_CLIENT_ID=
VF_YOUTUBE_CLIENT_SECRET=
VF_YOUTUBE_REDIRECT_URI=http://127.0.0.1:8787/api/v1/accounts/youtube/callback
VF_INSTAGRAM_APP_ID=
VF_INSTAGRAM_APP_SECRET=
VF_INSTAGRAM_REDIRECT_URI=http://127.0.0.1:8787/api/v1/accounts/instagram/callback
VF_TIKTOK_CLIENT_KEY=
VF_TIKTOK_CLIENT_SECRET=
VF_TIKTOK_REDIRECT_URI=http://127.0.0.1:8787/api/v1/accounts/tiktok/callback
"@
  Set-Content -Path $envPath -Value $envContent -Encoding utf8
  Protect-FileAcl $envPath
  Write-Output "Generated isolated .env with restricted NTFS ACL."
} else {
  Write-Output "Preserving existing .env"
}

# Load .env variables into process scope
$envMap = @{}
foreach ($line in Get-Content $envPath) {
  $trimmed = $line.Trim()
  if ($trimmed -and -not $trimmed.StartsWith('#') -and $trimmed.Contains('=')) {
    $idx = $trimmed.IndexOf('=')
    $k = $trimmed.Substring(0, $idx).Trim()
    $v = $trimmed.Substring($idx + 1).Trim()
    $envMap[$k] = $v
    [System.Environment]::SetEnvironmentVariable($k, $v, "Process")
  }
}

$pgUser = $envMap["VF_PG_USER"]
$pgPass = $envMap["VF_PG_PASSWORD"]
$pgPort = $envMap["VF_PG_PORT"]
$pgDb = $envMap["VF_PG_DB"]

# 2. Initialize PostgreSQL 17 data directory if absent
if (-not (Test-Path (Join-Path $pgData "PG_VERSION"))) {
  New-Item -ItemType Directory -Path (Split-Path $pgData) -Force | Out-Null
  $pwFile = Join-Path $dataDir "secrets\.pginit.tmp"
  [System.IO.File]::WriteAllText($pwFile, $pgPass, (New-Object System.Text.UTF8Encoding($false)))
  try {
    & (Join-Path $pgBin "initdb.exe") -D $pgData -U $pgUser --pwfile=$pwFile -E UTF8 --auth=scram-sha-256 --locale=C | Out-Null
  } finally {
    if (Test-Path $pwFile) { Remove-Item $pwFile -Force }
  }
  $pgConf = Join-Path $pgData "postgresql.conf"
  Add-Content -Path $pgConf -Value @"

# Viral Factory AI Studio isolated loopback config
listen_addresses = '127.0.0.1'
port = $pgPort
max_connections = 50
shared_buffers = 128MB
timezone = 'UTC'
log_timezone = 'UTC'
"@
  Write-Output "Initialized PostgreSQL 17 cluster at $pgData (127.0.0.1:$pgPort)"
}

# 3. Start PostgreSQL if not running
$pgLog = Join-Path $logsDir "postgres.log"
$statusCheck = & (Join-Path $pgBin "pg_ctl.exe") -D $pgData status 2>&1
if ($LASTEXITCODE -ne 0) {
  & (Join-Path $pgBin "pg_ctl.exe") -D $pgData -l $pgLog -o "-p $pgPort -h 127.0.0.1" -w start
  Write-Output "PostgreSQL 17 started on 127.0.0.1:$pgPort"
} else {
  Write-Output "PostgreSQL 17 already running on 127.0.0.1:$pgPort"
}

# 4. Ensure database & n8n schema exist
$env:PGPASSWORD = $pgPass
$dbExists = & (Join-Path $pgBin "psql.exe") -h 127.0.0.1 -p $pgPort -U $pgUser -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$pgDb'"
if (("$dbExists").Trim() -ne "1") {
  & (Join-Path $pgBin "createdb.exe") -h 127.0.0.1 -p $pgPort -U $pgUser -E UTF8 $pgDb
  Write-Output "Created PostgreSQL database '$pgDb'"
}
& (Join-Path $pgBin "psql.exe") -h 127.0.0.1 -p $pgPort -U $pgUser -d $pgDb -c "CREATE SCHEMA IF NOT EXISTS n8n;" | Out-Null

# 5. Store core secrets in Windows DPAPI Vault & run Alembic migrations + seed
Set-Location $AppRoot
$versionsDir = Join-Path $AppRoot "vf_core\migrations\versions"
New-Item -ItemType Directory -Path $versionsDir -Force | Out-Null
$existingMig = Get-ChildItem $versionsDir -Filter "*.py" -ErrorAction SilentlyContinue
if (-not $existingMig) {
  & (Join-Path $AppRoot "runtime\venv\Scripts\alembic.exe") revision --autogenerate -m "initial_27_tables"
  if ($LASTEXITCODE -ne 0) { throw "alembic revision failed" }
}
& (Join-Path $AppRoot "runtime\venv\Scripts\alembic.exe") upgrade head
if ($LASTEXITCODE -ne 0) { throw "alembic upgrade failed" }

& $pyExe -c @"
from vf_core.config import get_settings
from vf_core.db import db_session
from vf_core.security import SecretVault
from vf_core.seed import seed_database

s = get_settings()
vault = SecretVault(s.secrets_dir)
vault.set_secret('core:local_api_token', s.local_api_token)
vault.set_secret('core:worker_hmac_secret', s.worker_hmac_secret)
vault.set_secret('core:n8n_encryption_key', s.n8n_encryption_key)
with db_session() as db:
    created = seed_database(db)
print('DPAPI VAULT + DB SEED OK:', created)
"@
if ($LASTEXITCODE -ne 0) { throw "seed failed" }
Write-Output "ENV + POSTGRESQL + ALEMBIC + DPAPI + SEED COMPLETE"
