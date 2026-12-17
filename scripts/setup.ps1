<#
.SYNOPSIS
  Repeatable, idempotent setup script for Viral Factory AI Studio.
  Verifies prerequisites, initializes DB/DPAPI/migrations, and creates Desktop shortcut.
#>
[CmdletBinding()]
param(
  [string]$AppRoot = "$env:LOCALAPPDATA\ViralFactoryAI",
  [switch]$SkipShortcut
)

$ErrorActionPreference = 'Stop'
Write-Output "=== Viral Factory AI Studio — Setup ==="

# 1. Pre-flight disk check
$drive = (Split-Path -Qualifier $AppRoot).TrimEnd(':')
$vol = Get-Volume -DriveLetter $drive -ErrorAction SilentlyContinue
if ($vol -and ($vol.SizeRemaining / 1GB) -lt 5) {
  throw "Insufficient free space on ${drive}: ($([math]::Round($vol.SizeRemaining/1GB,2)) GB). Move media storage to another drive."
}

# 2. Initialize environment, DPAPI vault, PostgreSQL 17, Alembic migrations, and seed data
& (Join-Path $AppRoot "scripts\init_env_and_db.ps1") -AppRoot $AppRoot

# 3. Create custom studio icon (.ico) & Desktop shortcut
if (-not $SkipShortcut) {
  $iconPath = Join-Path $AppRoot "assets\studio_icon.ico"
  $pyExe = Join-Path $AppRoot "runtime\venv\Scripts\python.exe"
  if ((Test-Path $pyExe) -and -not (Test-Path $iconPath)) {
    & $pyExe -c @"
from pathlib import Path
from PIL import Image, ImageDraw
img = Image.new('RGBA', (256, 256), (20, 24, 31, 255))
d = ImageDraw.Draw(img)
d.rounded_rectangle([14, 14, 242, 242], radius=56, fill=(24, 30, 40, 255), outline=(232, 168, 56, 255), width=8)
# Minimal geometric studio shutter / play mark
d.polygon([(94, 72), (186, 128), (94, 184)], fill=(232, 168, 56, 255))
d.ellipse([62, 62, 82, 82], fill=(77, 163, 255, 255))
Path(r'$iconPath').parent.mkdir(parents=True, exist_ok=True)
img.save(r'$iconPath', format='ICO', sizes=[(256,256),(128,128),(64,64),(48,48),(32,32),(16,16)])
"@
  }
  $desktop = [Environment]::GetFolderPath('Desktop')
  $lnkPath = Join-Path $desktop "Viral Factory AI Studio.lnk"
  $wsh = New-Object -ComObject WScript.Shell
  $sc = $wsh.CreateShortcut($lnkPath)
  $sc.TargetPath = "powershell.exe"
  $sc.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$AppRoot\scripts\launch_studio.ps1`""
  $sc.WorkingDirectory = $AppRoot
  $sc.Description = "Viral Factory AI Studio — Local Autonomous Short Video Production Studio"
  if (Test-Path $iconPath) { $sc.IconLocation = $iconPath }
  $sc.Save()
  Write-Output "[OK] Desktop shortcut created: $lnkPath"
}

& (Join-Path $AppRoot "scripts\doctor.ps1") -AppRoot $AppRoot
Write-Output "=== Setup Complete ==="
