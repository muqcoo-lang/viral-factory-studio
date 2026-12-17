<#
.SYNOPSIS
  Check live health and resource status of Viral Factory AI Studio services.
#>
[CmdletBinding()]
param(
  [string]$AppRoot = "$env:LOCALAPPDATA\ViralFactoryAI"
)

$ErrorActionPreference = 'Continue'

function Check-Port([string]$Label, [int]$Port) {
  $c = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($c) {
    Write-Output ("[UP]   {0,-20} {1}:{2}" -f $Label, $c.LocalAddress, $Port)
  } else {
    Write-Output ("[DOWN] {0,-20} 127.0.0.1:{1}" -f $Label, $Port)
  }
}

Write-Output "=== Viral Factory AI Studio — Service Status ==="
Check-Port "Control API + UI" 8787
Check-Port "PostgreSQL 17" 5435
Check-Port "n8n Orchestrator" 5678
Check-Port "Lemonade Server" 13305

try {
  $h = Invoke-RestMethod -Uri "http://127.0.0.1:8787/api/v1/health" -TimeoutSec 3 -ErrorAction Stop
  Write-Output ("API Health: status={0}, db={1}, lemonade={2}, kill_switch={3}" -f $h.status, $h.database, $h.lemonade, $h.publish_kill_switch)
} catch {
  Write-Output "API Health: unreachable"
}
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
  nvidia-smi --query-gpu=name,memory.used,memory.free,temperature.gpu --format=csv
}
