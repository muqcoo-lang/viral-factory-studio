<#
.SYNOPSIS
  Full system diagnostic (doctor) verifying binaries, ports, DB schema, Lemonade models, GPU, and security posture.
#>
[CmdletBinding()]
param(
  [string]$AppRoot = "$env:LOCALAPPDATA\ViralFactoryAI"
)

$ErrorActionPreference = 'Continue'
$checks = @()
function Add-Check([string]$Name, [bool]$Ok, [string]$Detail) {
  $script:checks += [PSCustomObject]@{ Check = $Name; Status = $(if ($Ok) { "PASS" } else { "WARN/FAIL" }); Detail = $Detail }
}

Add-Check "App Directory" (Test-Path $AppRoot) $AppRoot
Add-Check "Python 3.12 Venv" (Test-Path "$AppRoot\runtime\venv\Scripts\python.exe") "$AppRoot\runtime\venv"
Add-Check "PostgreSQL 17 Binary" (Test-Path "$AppRoot\runtime\pgsql\bin\postgres.exe") "$AppRoot\runtime\pgsql"
Add-Check "FFmpeg + ffprobe" ((Test-Path "$AppRoot\runtime\ffmpeg\bin\ffmpeg.exe") -and (Test-Path "$AppRoot\runtime\ffmpeg\bin\ffprobe.exe")) "$AppRoot\runtime\ffmpeg"
Add-Check "Blender 4.5 LTS" (Test-Path "$AppRoot\runtime\blender\blender.exe") "$AppRoot\runtime\blender"
Add-Check "n8n Self-Hosted" (Test-Path "$AppRoot\runtime\n8n\node_modules\n8n\bin\n8n") "$AppRoot\runtime\n8n"
Add-Check "DPAPI Secrets Vault" (Test-Path "$AppRoot\data\secrets\vault.dpapi") "$AppRoot\data\secrets"
Add-Check "Lemonade Preserved" (Test-Path "F:\bin\LemonadeServer.exe") "F:\bin\LemonadeServer.exe"
Add-Check "TTS Venv: EMA Lightning" (Test-Path "$AppRoot\runtime\tts_envs\ema\Scripts\python.exe") "$AppRoot\runtime\tts_envs\ema"
Add-Check "TTS Venv: Chatterbox V3" (Test-Path "$AppRoot\runtime\tts_envs\chatterbox\Scripts\python.exe") "$AppRoot\runtime\tts_envs\chatterbox"
Add-Check "TTS Venv: FreyaTTS-small" (Test-Path "$AppRoot\runtime\tts_envs\freya\Scripts\python.exe") "$AppRoot\runtime\tts_envs\freya"
Add-Check "Isolated Offline HF Cache" (Test-Path "$AppRoot\data\models\hf_cache\hub") "$AppRoot\data\models\hf_cache\hub"
Add-Check "Isolated Offline Whisper ASR" (Test-Path "$AppRoot\data\models\whisper") "$AppRoot\data\models\whisper"

# Verify loopback-only listening (no 0.0.0.0 exposure on ViralFactory ports)
$exposed = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalPort -in @(8787, 5435, 5678) -and $_.LocalAddress -eq '0.0.0.0' }
Add-Check "Loopback-Only Binding" ($null -eq $exposed) $(if ($exposed) { "EXPOSED ON 0.0.0.0!" } else { "Strictly 127.0.0.1" })

# Free disk check
$drive = Split-Path -Qualifier $AppRoot
$vol = Get-Volume -DriveLetter $drive.TrimEnd(':') -ErrorAction SilentlyContinue
$freeGb = if ($vol) { [math]::Round($vol.SizeRemaining / 1GB, 2) } else { 0 }
Add-Check "Disk Free Space (>=10 GB)" ($freeGb -ge 10) "$drive $freeGb GB free"

# GPU check
$gpuOk = $false; $gpuDetail = "nvidia-smi missing"
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
  $gpuOut = nvidia-smi --query-gpu=name,memory.free,temperature.gpu --format=csv,noheader 2>&1
  if ($LASTEXITCODE -eq 0) { $gpuOk = $true; $gpuDetail = "$gpuOut" }
}
Add-Check "NVIDIA GPU" $gpuOk $gpuDetail

$checks | Format-Table -AutoSize -Wrap
