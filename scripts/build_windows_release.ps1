<#
.SYNOPSIS
  Build a development Windows 11 x64 ViralFactoryStudio.exe, Uninstall-ViralFactoryStudio.exe,
  and self-contained ViralFactoryStudio-Setup-x64.exe via .NET 8 WindowsDesktop + Edge WebView2
  plus release/SHA256SUMS.txt. Review the staging tree before distribution.
#>
[CmdletBinding()]
param(
  [string]$AppRoot = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath (Join-Path $AppRoot 'apps/studio/dist/index.html'))) {
  throw 'Run npm ci and npm run build inside apps/studio first.'
}
$desktopDir = Join-Path $AppRoot "apps\desktop-win"
$releaseDir = Join-Path $AppRoot "release"
$stageDir = Join-Path $releaseDir "ViralFactoryStudio"
$payloadZip = Join-Path $desktopDir "payload_commercial.zip"

New-Item -ItemType Directory -Path $releaseDir -Force | Out-Null

Write-Host "=== [1/5] Building ViralFactoryStudio.exe & Uninstall-ViralFactoryStudio.exe (.NET 8 win-x64) ==="
$pubLauncher = Join-Path $desktopDir "out_launcher"
$pubUninst = Join-Path $desktopDir "out_uninst"
$pubSetup = Join-Path $desktopDir "out_setup"
foreach ($d in @($pubLauncher, $pubUninst, $pubSetup)) {
  if (Test-Path $d) { Remove-Item $d -Recurse -Force }
}

dotnet publish "$desktopDir\ViralFactoryStudio\ViralFactoryStudio.csproj" -c Release -r win-x64 --self-contained true -p:DebugType=None -p:DebugSymbols=false -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true -p:EnableCompressionInSingleFile=true -o $pubLauncher
if ($LASTEXITCODE -ne 0) { throw "ViralFactoryStudio.exe publish failed" }

dotnet publish "$desktopDir\UninstallStudio\UninstallStudio.csproj" -c Release -r win-x64 --self-contained true -p:DebugType=None -p:DebugSymbols=false -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true -p:EnableCompressionInSingleFile=true -o $pubUninst
if ($LASTEXITCODE -ne 0) { throw "Uninstall-ViralFactoryStudio.exe publish failed" }

Write-Host "=== [2/5] Staging Clean Commercial Release Folder (Zero .env / Zero data / Zero media / Zero n8n) ==="
if (Test-Path $stageDir) { Remove-Item $stageDir -Recurse -Force }
New-Item -ItemType Directory -Path $stageDir -Force | Out-Null

Copy-Item "$pubLauncher\ViralFactoryStudio.exe" "$stageDir\ViralFactoryStudio.exe" -Force
# Copy WebView2Loader.dll if emitted alongside single-file
Get-ChildItem $pubLauncher -Filter "*.dll" | ForEach-Object { Copy-Item $_.FullName (Join-Path $stageDir $_.Name) -Force }
Copy-Item "$pubUninst\Uninstall-ViralFactoryStudio.exe" "$stageDir\Uninstall-ViralFactoryStudio.exe" -Force
Copy-Item "$AppRoot\THIRD_PARTY_NOTICES.txt" "$releaseDir\THIRD_PARTY_NOTICES.txt" -Force
if (Test-Path "$AppRoot\LICENSE") { Copy-Item "$AppRoot\LICENSE" "$stageDir\LICENSE" -Force }
Copy-Item "$releaseDir\THIRD_PARTY_NOTICES.txt" "$stageDir\THIRD_PARTY_NOTICES.txt" -Force
if (Test-Path "$releaseDir\sbom.cdx.json") {
  Copy-Item "$releaseDir\sbom.cdx.json" "$stageDir\sbom.cdx.json" -Force
}

$copyTree = @(
  @("manifests", "manifests"),
  @("apps\studio\dist", "apps\studio\dist"),
  @("apps\control-api", "apps\control-api"),
  @("vf_core", "vf_core"),
  @("services", "services"),
  @("engines", "engines"),
  @("assets", "assets"),
  @("contracts", "contracts"),
  @("agents", "agents"),
  @("scripts", "scripts")
)

foreach ($pair in $copyTree) {
  $src = Join-Path $AppRoot $pair[0]
  $dst = Join-Path $stageDir $pair[1]
  if (-not (Test-Path -LiteralPath $src)) { throw "Missing build input: $src" }
  if (Test-Path $src) {
    New-Item -ItemType Directory -Path (Split-Path $dst) -Force | Out-Null
    Copy-Item -Path $src -Destination $dst -Recurse -Force
  }
}

Get-ChildItem $stageDir -Recurse -Directory -Filter "n8n" | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

Get-ChildItem $stageDir -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
Get-ChildItem $stageDir -Force -Recurse -File -Include "*.pyc",".env",".env.*","*.pgdump" | Remove-Item -Force -ErrorAction SilentlyContinue

# Strict commercial hygiene assertion
$forbidden = Get-ChildItem $stageDir -Recurse -Force | Where-Object {
  $_.Name -match '^(?:\.env(?:\..*)?|\.git|secrets|backups|logs|credentials\.json|.*\.(?:pdb|log|sqlite3?|db|pgdump|pem|p12|pfx|key))$' -or $_.FullName -match "\\n8n(\\|$)" -or $_.FullName -match "\\voice_clones(\\|$)"
}
$privatePaths = Get-ChildItem -LiteralPath $stageDir -Recurse -File -Force | Where-Object {
  $_.Extension -in '.py','.ps1','.js','.json','.html','.txt','.md','.css' -and
  (Select-String -LiteralPath $_.FullName -SimpleMatch -Quiet -Pattern $env:USERPROFILE,($env:USERPROFILE.Replace('\','/')),($env:USERPROFILE.Replace('\','\\')))
}
if ($privatePaths) { throw 'Local profile path detected. Review staged text files.' }
if ($forbidden) {
  throw "COMMERCIAL HYGIENE VIOLATION: Forbidden files found in release stage: $($forbidden.FullName -join ', ')"
}

Write-Host "=== [3/5] Packing Commercial Payload ZIP ==="
if (Test-Path $payloadZip) { Remove-Item $payloadZip -Force }
Compress-Archive -Path "$stageDir\*" -DestinationPath $payloadZip -CompressionLevel Optimal -Force
Write-Host "Payload ZIP bytes: $((Get-Item $payloadZip).Length)"

Write-Host "=== [4/5] Building Self-Contained Single-File ViralFactoryStudio-7.0-Setup-x64.exe ==="
dotnet publish "$desktopDir\SetupInstaller\SetupInstaller.csproj" -c Release -r win-x64 --self-contained true -p:DebugType=None -p:DebugSymbols=false -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true -p:EnableCompressionInSingleFile=true -o $pubSetup
if ($LASTEXITCODE -ne 0) { throw "ViralFactoryStudio-7.0-Setup-x64.exe publish failed" }
Copy-Item "$pubSetup\ViralFactoryStudio-7.0-Setup-x64.exe" "$releaseDir\ViralFactoryStudio-7.0-Setup-x64.exe" -Force

Write-Host "=== [5/5] Generating release/SHA256SUMS.txt ==="
$filesToHash = @(
  "ViralFactoryStudio-7.0-Setup-x64.exe",
  "ViralFactoryStudio\ViralFactoryStudio.exe",
  "ViralFactoryStudio\Uninstall-ViralFactoryStudio.exe",
  "sbom.cdx.json",
  "THIRD_PARTY_NOTICES.txt"
)
$lines = @()
foreach ($rel in $filesToHash) {
  $full = Join-Path $releaseDir $rel
  if (Test-Path $full) {
    $h = (Get-FileHash -Path $full -Algorithm SHA256).Hash.ToLower()
    $sz = (Get-Item $full).Length
    $lines += "$h  $rel  ($sz bytes)"
  }
}
Set-Content -Path (Join-Path $releaseDir "SHA256SUMS.txt") -Value $lines -Encoding utf8
Write-Host "WINDOWS_RELEASE_BUILD_COMPLETE"
Get-Content (Join-Path $releaseDir "SHA256SUMS.txt")
