<#
.SYNOPSIS
  Gracefully stop Viral Factory AI Studio managed services without touching Lemonade or other user apps.
#>
[CmdletBinding()]
param(
  [string]$AppRoot = "$env:LOCALAPPDATA\ViralFactoryAI"
)

$ErrorActionPreference = 'Continue'
$pidsDir = Join-Path $AppRoot "data\pids"

$canonicalRoot = [System.IO.Path]::GetFullPath($AppRoot).ToLowerInvariant()
foreach ($name in @("media-worker", "control-api", "n8n")) {
  $pidFile = Join-Path $pidsDir "$name.pid"
  if (Test-Path $pidFile) {
    $pidVal = [int](Get-Content $pidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($pidVal) {
      $procInfo = Get-CimInstance Win32_Process -Filter "ProcessId=$pidVal" -ErrorAction SilentlyContinue
      $cmdLine = if ($procInfo -and $procInfo.CommandLine) { $procInfo.CommandLine.ToLowerInvariant() } else { "" }
      if ($procInfo -and $cmdLine.Contains($canonicalRoot)) {
        Stop-Process -Id $pidVal -Force -ErrorAction SilentlyContinue
        Write-Output "[STOPPED] $name (PID $pidVal)"
      } elseif ($procInfo) {
        Write-Warning "Skipping PID $pidVal ($name): process command line does not match $AppRoot (possible PID reuse)."
      }
    }
    Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
  }
}

$pgBin = Join-Path $AppRoot "runtime\pgsql\bin\pg_ctl.exe"
$pgData = Join-Path $AppRoot "data\db\pgdata"
if ((Test-Path $pgBin) -and (Test-Path (Join-Path $pgData "postmaster.pid"))) {
  & $pgBin -D $pgData -m fast stop | Out-Null
  Write-Output "[STOPPED] PostgreSQL 17"
}
Write-Output "Viral Factory AI Studio stopped. Existing Lemonade installation preserved untouched."
