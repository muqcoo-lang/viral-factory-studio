<#
.SYNOPSIS
  Verify checksum and restore a Viral Factory AI Studio backup archive into PostgreSQL and config directories.
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)][string]$ArchivePath,
  [string]$AppRoot = "$env:LOCALAPPDATA\ViralFactoryAI",
  [switch]$DryRun,
  [switch]$AllowUnverified
)

$ErrorActionPreference = 'Stop'
if (-not (Test-Path $ArchivePath)) { throw "Backup archive not found: $ArchivePath" }

$shaFile = "$ArchivePath.sha256"
if (Test-Path $shaFile) {
  $expected = ((Get-Content $shaFile | Select-Object -First 1).Trim() -split '\s+')[0].ToLower()
  $actual = (Get-FileHash -Path $ArchivePath -Algorithm SHA256).Hash.ToLower()
  if ($actual -ne $expected) { throw "Backup SHA-256 verification FAILED! expected=$expected actual=$actual" }
  Write-Output "[OK] Backup SHA-256 verified: $actual"
} elseif (-not $AllowUnverified) {
  throw "Backup SHA-256 checksum file missing ($shaFile). Refusing unverified restore unless -AllowUnverified is passed."
} else {
  Write-Warning "Proceeding without SHA-256 verification due to explicit -AllowUnverified flag."
}

$stage = Join-Path $AppRoot ("data\backups\restore_stage_" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $stage -Force | Out-Null

try {
  Expand-Archive -Path $ArchivePath -DestinationPath $stage -Force
  $manifestPath = Join-Path $stage "backup_manifest.json"
  if (-not (Test-Path $manifestPath)) { throw "Missing backup_manifest.json inside archive" }
  $manifest = Get-Content $manifestPath -Raw | ConvertFrom-Json
  Write-Output "Backup manifest: version=$($manifest.app_version), created=$($manifest.created_at_utc)"

  $dumpFile = Join-Path $stage "viralfactory.pgdump"
  if (-not (Test-Path $dumpFile)) { throw "Missing viralfactory.pgdump inside archive" }

  if ($DryRun) {
    Write-Output "[DRY-RUN OK] Archive structure and checksum verified."
    return
  }

  $envMap = @{}
  foreach ($line in Get-Content (Join-Path $AppRoot ".env")) {
    $t = $line.Trim()
    if ($t -and -not $t.StartsWith('#') -and $t.Contains('=')) {
      $idx = $t.IndexOf('=')
      $envMap[$t.Substring(0, $idx).Trim()] = $t.Substring($idx + 1).Trim()
    }
  }
  $env:PGPASSWORD = $envMap["VF_PG_PASSWORD"]
  $pgRestore = Join-Path $AppRoot "runtime\pgsql\bin\pg_restore.exe"
  & $pgRestore -h 127.0.0.1 -p $envMap["VF_PG_PORT"] -U $envMap["VF_PG_USER"] -d $envMap["VF_PG_DB"] --clean --if-exists $dumpFile
  if ($LASTEXITCODE -ne 0) { throw "pg_restore returned exit code $LASTEXITCODE" }

  foreach ($sub in @("agents\prompts", "contracts", "workflows\n8n")) {
    $src = Join-Path $stage $sub
    if (Test-Path $src) {
      Copy-Item -Path "$src\*" -Destination (Join-Path $AppRoot $sub) -Recurse -Force
    }
  }
  Write-Output "[OK] Restore completed successfully."
} finally {
  $env:PGPASSWORD = $null
  if (Test-Path $stage) { Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue }
}
