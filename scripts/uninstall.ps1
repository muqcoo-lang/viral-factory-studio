<#
.SYNOPSIS
  Safe uninstaller targeting ONLY ViralFactoryAI directories and shortcut.
  NEVER touches existing Lemonade installation, Hugging Face caches, or shared tools.
#>
[CmdletBinding()]
param(
  [string]$AppRoot = "$env:LOCALAPPDATA\ViralFactoryAI",
  [string]$ExportBackupTo = "",
  [switch]$Force
)

$ErrorActionPreference = 'Stop'

if (-not $Force) {
  throw "Safety guard: pass -Force to confirm uninstalling ONLY $AppRoot (Lemonade and shared tools are preserved)."
}

# Canonicalize and strictly verify target path is ViralFactoryAI with sentinel files & zero reparse points
$canonicalRoot = [System.IO.Path]::GetFullPath($AppRoot).TrimEnd('\')
$expectedDefault = [System.IO.Path]::GetFullPath("$env:LOCALAPPDATA\ViralFactoryAI").TrimEnd('\')
if ((Split-Path $canonicalRoot -Leaf) -ne "ViralFactoryAI") {
  throw "Refusing to uninstall non-ViralFactoryAI directory: $canonicalRoot"
}
if ($canonicalRoot -ne $expectedDefault) {
  if (-not ((Test-Path (Join-Path $canonicalRoot "vf_core\config.py")) -and (Test-Path (Join-Path $canonicalRoot "pyproject.toml")))) {
    throw "Safety guard: sentinel files missing in $canonicalRoot; refusing uninstall."
  }
}
if (Test-Path $canonicalRoot) {
  $rootItem = Get-Item -LiteralPath $canonicalRoot -Force
  if ($rootItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
    throw "Safety guard: refusing to traverse NTFS junction/symlink at $canonicalRoot"
  }
  $childReparse = Get-ChildItem -LiteralPath $canonicalRoot -Directory -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Attributes -band [System.IO.FileAttributes]::ReparsePoint }
  if ($childReparse) {
    throw "Safety guard: refusing to uninstall directory containing NTFS reparse points: $($childReparse.FullName -join ', ')"
  }
}
$AppRoot = $canonicalRoot

if ($ExportBackupTo) {
  New-Item -ItemType Directory -Path $ExportBackupTo -Force | Out-Null
  $bJson = & (Join-Path $AppRoot "scripts\backup.ps1") -AppRoot $AppRoot | ConvertFrom-Json
  Copy-Item -Path $bJson.archive_path -Destination $ExportBackupTo -Force
  Copy-Item -Path "$($bJson.archive_path).sha256" -Destination $ExportBackupTo -Force
  Write-Output "[OK] Pre-uninstall backup exported to $ExportBackupTo"
}

& (Join-Path $AppRoot "scripts\stop.ps1") -AppRoot $AppRoot

$lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) "Viral Factory AI Studio.lnk"
if (Test-Path $lnk) {
  Remove-Item $lnk -Force
  Write-Output "[REMOVED] Desktop shortcut: $lnk"
}

if (Test-Path $AppRoot) {
  Remove-Item -Path $AppRoot -Recurse -Force
  Write-Output "[REMOVED] $AppRoot"
}
Write-Output "Uninstall complete. Lemonade and all other user projects remain untouched."
