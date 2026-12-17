<#
.SYNOPSIS
  Start all Viral Factory AI Studio services cleanly (single-instance safe, loopback-only).
  Preserves existing Lemonade installation without modifying its configuration.
#>
[CmdletBinding()]
param(
  [string]$AppRoot = "$env:LOCALAPPDATA\ViralFactoryAI",
  [switch]$SkipN8n,
  [switch]$SkipWorker
)

$ErrorActionPreference = 'Stop'

function Test-PortListening([int]$Port) {
  $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
  return ($null -ne $conn)
}

# 0. Start existing Lemonade Server BEFORE loading ViralFactoryAI .env secrets into process environment
if (-not (Test-PortListening 13305)) {
  if (Test-Path "F:\bin\LemonadeServer.exe") {
    Start-Process -FilePath "F:\bin\LemonadeServer.exe" -WorkingDirectory "F:\bin" -WindowStyle Hidden
    Start-Sleep -Seconds 2
    Write-Output "[OK] Started existing LemonadeServer.exe on 127.0.0.1:13305 (isolated env)"
  } else {
    Write-Output "[WARN] Lemonade Server not listening on 13305 and F:\bin\LemonadeServer.exe not found"
  }
} else {
  Write-Output "[OK] Lemonade Server already listening on 127.0.0.1:13305"
}

$envPath = Join-Path $AppRoot ".env"
if (-not (Test-Path $envPath)) {
  & (Join-Path $AppRoot "scripts\init_env_and_db.ps1") -AppRoot $AppRoot
}

$envMap = @{}
foreach ($line in Get-Content $envPath) {
  $t = $line.Trim()
  if ($t -and -not $t.StartsWith('#') -and $t.Contains('=')) {
    $idx = $t.IndexOf('=')
    $k = $t.Substring(0, $idx).Trim()
    $v = $t.Substring($idx + 1).Trim()
    $envMap[$k] = $v
    [System.Environment]::SetEnvironmentVariable($k, $v, "Process")
  }
}

$logsDir = Join-Path $AppRoot "data\logs"
$pidsDir = Join-Path $AppRoot "data\pids"
New-Item -ItemType Directory -Path $logsDir, $pidsDir -Force | Out-Null

# 1. PostgreSQL 17 Portable (127.0.0.1:5435)
$pgPort = [int]($envMap["VF_PG_PORT"])
$pgBin = Join-Path $AppRoot "runtime\pgsql\bin"
$pgData = Join-Path $AppRoot "data\db\pgdata"
if (-not (Test-PortListening $pgPort)) {
  & (Join-Path $pgBin "pg_ctl.exe") -D $pgData -l (Join-Path $logsDir "postgres.log") -o "-p $pgPort -h 127.0.0.1" -w start | Out-Null
  Write-Output "[OK] PostgreSQL 17 started on 127.0.0.1:$pgPort"
} else {
  Write-Output "[OK] PostgreSQL 17 already listening on 127.0.0.1:$pgPort"
}

# 3. Control Plane API (FastAPI on 127.0.0.1:8787)
$apiPort = [int]($envMap["VF_API_PORT"])
$pyExe = Join-Path $AppRoot "runtime\venv\Scripts\python.exe"
if (-not (Test-PortListening $apiPort)) {
  $apiOut = Join-Path $logsDir "control-api.out.log"
  $apiErr = Join-Path $logsDir "control-api.err.log"
  $apiProc = Start-Process -FilePath $pyExe `
    -ArgumentList "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "$apiPort", "--app-dir", "$AppRoot\apps\control-api" `
    -WorkingDirectory $AppRoot `
    -WindowStyle Hidden `
    -RedirectStandardOutput $apiOut `
    -RedirectStandardError $apiErr `
    -PassThru
  Set-Content -Path (Join-Path $pidsDir "control-api.pid") -Value $apiProc.Id
  for ($i = 0; $i -lt 30; $i++) {
    try {
      $r = Invoke-RestMethod -Uri "http://127.0.0.1:$apiPort/api/v1/health" -TimeoutSec 2 -ErrorAction Stop
      if ($r.status) { break }
    } catch { Start-Sleep -Milliseconds 300 }
  }
  Write-Output "[OK] Control Plane API started on 127.0.0.1:$apiPort (PID $($apiProc.Id))"
} else {
  Write-Output "[OK] Control Plane API already listening on 127.0.0.1:$apiPort"
}

# 4. Windows Media Worker (single instance)
if (-not $SkipWorker) {
  $workerPidFile = Join-Path $pidsDir "media-worker.pid"
  $workerAlive = $false
  if (Test-Path $workerPidFile) {
    $wpid = [int](Get-Content $workerPidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($wpid -and (Get-Process -Id $wpid -ErrorAction SilentlyContinue)) { $workerAlive = $true }
  }
  if (-not $workerAlive) {
    $wOut = Join-Path $logsDir "media-worker.out.log"
    $wErr = Join-Path $logsDir "media-worker.err.log"
    $wProc = Start-Process -FilePath $pyExe `
      -ArgumentList "$AppRoot\services\media-worker\worker.py" `
      -WorkingDirectory $AppRoot `
      -WindowStyle Hidden `
      -RedirectStandardOutput $wOut `
      -RedirectStandardError $wErr `
      -PassThru
    Set-Content -Path $workerPidFile -Value $wProc.Id
    Write-Output "[OK] Windows Media Worker started (PID $($wProc.Id))"
  } else {
    Write-Output "[OK] Windows Media Worker already running"
  }
}

# 5. Self-Hosted n8n Orchestrator (127.0.0.1:5678, PostgreSQL backend, ExecuteCommand disabled)
if (-not $SkipN8n) {
  if (-not (Test-PortListening 5678)) {
    $n8nBin = Join-Path $AppRoot "runtime\n8n\node_modules\n8n\bin\n8n"
    $node24 = "C:\Program Files\nodejs\node.exe"
    if ((Test-Path $n8nBin) -and (Test-Path $node24)) {
      $env:N8N_HOST = "127.0.0.1"
      $env:N8N_PORT = "5678"
      $env:N8N_LISTEN_ADDRESS = "127.0.0.1"
      $env:N8N_PROTOCOL = "http"
      $env:N8N_USER_FOLDER = (Join-Path $AppRoot "data\n8n")
      $env:N8N_ENCRYPTION_KEY = $envMap["VF_N8N_ENCRYPTION_KEY"]
      $env:GENERIC_TIMEZONE = $envMap["VF_TIMEZONE"]
      $env:TZ = $envMap["VF_TIMEZONE"]
      $env:DB_TYPE = "postgresdb"
      $env:DB_POSTGRESDB_HOST = "127.0.0.1"
      $env:DB_POSTGRESDB_PORT = "$pgPort"
      $env:DB_POSTGRESDB_DATABASE = $envMap["VF_PG_DB"]
      $env:DB_POSTGRESDB_USER = $envMap["VF_PG_USER"]
      $env:DB_POSTGRESDB_PASSWORD = $envMap["VF_PG_PASSWORD"]
      $env:DB_POSTGRESDB_SCHEMA = "n8n"
      $env:N8N_DIAGNOSTICS_ENABLED = "false"
      $env:N8N_PERSONALIZATION_ENABLED = "false"
      $env:N8N_VERSION_NOTIFICATIONS_ENABLED = "false"
      $env:N8N_SECURE_COOKIE = "false"
      $env:NODES_EXCLUDE = '["n8n-nodes-base.executeCommand","n8n-nodes-base.ssh","n8n-nodes-base.readWriteFile","n8n-nodes-base.localFileTrigger"]'
      $env:VF_CONTROL_API_URL = "http://127.0.0.1:$apiPort"
      $env:VF_N8N_WEBHOOK_SECRET = $envMap["VF_N8N_WEBHOOK_SECRET"]

      $nOut = Join-Path $logsDir "n8n.out.log"
      $nErr = Join-Path $logsDir "n8n.err.log"
      $nProc = Start-Process -FilePath $node24 `
        -ArgumentList $n8nBin, "start" `
        -WorkingDirectory (Join-Path $AppRoot "runtime\n8n") `
        -WindowStyle Hidden `
        -RedirectStandardOutput $nOut `
        -RedirectStandardError $nErr `
        -PassThru
      Set-Content -Path (Join-Path $pidsDir "n8n.pid") -Value $nProc.Id
      Write-Output "[OK] n8n Orchestrator starting on 127.0.0.1:5678 (PID $($nProc.Id))"
    } else {
      Write-Output "[WARN] n8n runtime not installed yet"
    }
  } else {
    Write-Output "[OK] n8n Orchestrator already listening on 127.0.0.1:5678"
  }
}
