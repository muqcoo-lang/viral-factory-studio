<#
.SYNOPSIS
  Create a verifiable backup archive (PostgreSQL dump, workflows, prompts, manifest; optional media & encrypted secrets).
#>
[CmdletBinding()]
param(
  [string]$AppRoot = "$env:LOCALAPPDATA\ViralFactoryAI",
  [switch]$IncludeMedia,
  [switch]$IncludeEncryptedSecrets,
  [int]$RetentionCount = 7
)

$ErrorActionPreference = 'Stop'

$envPath = Join-Path $AppRoot ".env"
$envMap = @{}
foreach ($line in Get-Content $envPath) {
  $t = $line.Trim()
  if ($t -and -not $t.StartsWith('#') -and $t.Contains('=')) {
    $idx = $t.IndexOf('=')
    $envMap[$t.Substring(0, $idx).Trim()] = $t.Substring($idx + 1).Trim()
  }
}

$ts = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ")
$backupDir = Join-Path $AppRoot "data\backups"
New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
$stageDir = Join-Path $backupDir "stage_$ts"
New-Item -ItemType Directory -Path $stageDir -Force | Out-Null

try {
  # 1. PostgreSQL dump
  $pgDump = Join-Path $AppRoot "runtime\pgsql\bin\pg_dump.exe"
  $env:PGPASSWORD = $envMap["VF_PG_PASSWORD"]
  & $pgDump -h 127.0.0.1 -p $envMap["VF_PG_PORT"] -U $envMap["VF_PG_USER"] -F c -f (Join-Path $stageDir "viralfactory.pgdump") $envMap["VF_PG_DB"]
  if ($LASTEXITCODE -ne 0) { throw "pg_dump failed" }

  # 2. Versioned prompts, contracts, workflows
  foreach ($sub in @("agents\prompts", "contracts", "workflows\n8n")) {
    $src = Join-Path $AppRoot $sub
    if (Test-Path $src) {
      $dst = Join-Path $stageDir $sub
      New-Item -ItemType Directory -Path (Split-Path $dst) -Force | Out-Null
      Copy-Item -Path $src -Destination $dst -Recurse -Force
    }
  }

  # 3. Optional encrypted secrets (only with explicit opt-in)
  if ($IncludeEncryptedSecrets) {
    $secSrc = Join-Path $AppRoot "data\secrets"
    if (Test-Path $secSrc) {
      Copy-Item -Path $secSrc -Destination (Join-Path $stageDir "encrypted_secrets") -Recurse -Force
    }
  }

  # 4. Optional media
  if ($IncludeMedia) {
    $mediaSrc = $envMap["VF_MEDIA_ROOT"]
    if ($mediaSrc -and (Test-Path $mediaSrc)) {
      Copy-Item -Path $mediaSrc -Destination (Join-Path $stageDir "media") -Recurse -Force
    }
  }

  # 5. Manifest
  $manifest = @{
    created_at_utc = $ts
    app_version = "1.0.0"
    includes_media = [bool]$IncludeMedia
    includes_encrypted_secrets = [bool]$IncludeEncryptedSecrets
    pg_db = $envMap["VF_PG_DB"]
  } | ConvertTo-Json -Depth 4
  Set-Content -Path (Join-Path $stageDir "backup_manifest.json") -Value $manifest -Encoding utf8

  # 6. Compress into verifiable zip
  $archivePath = Join-Path $backupDir "vf_backup_$ts.zip"
  Compress-Archive -Path "$stageDir\*" -DestinationPath $archivePath -Force
  $sha = (Get-FileHash -Path $archivePath -Algorithm SHA256).Hash.ToLower()
  $size = (Get-Item $archivePath).Length
  Set-Content -Path "$archivePath.sha256" -Value "$sha  $(Split-Path $archivePath -Leaf)" -Encoding utf8

  # 7. Safe retention policy (only delete oldest if > RetentionCount AND current backup verified)
  if ((Test-Path $archivePath) -and ($size -gt 0) -and ($RetentionCount -ge 1)) {
    $all = Get-ChildItem $backupDir -Filter "vf_backup_*.zip" | Sort-Object LastWriteTimeUtc -Descending
    if ($all.Count -gt $RetentionCount) {
      $all | Select-Object -Skip $RetentionCount | ForEach-Object {
        Remove-Item $_.FullName -Force -ErrorAction SilentlyContinue
        Remove-Item "$($_.FullName).sha256" -Force -ErrorAction SilentlyContinue
      }
    }
  }

  $result = [PSCustomObject]@{
    archive_path = $archivePath
    size_bytes = $size
    sha256 = $sha
    includes_media = [bool]$IncludeMedia
    includes_encrypted_secrets = [bool]$IncludeEncryptedSecrets
  }
  $result | ConvertTo-Json -Compress
} finally {
  if (Test-Path $stageDir) { Remove-Item $stageDir -Recurse -Force -ErrorAction SilentlyContinue }
}
