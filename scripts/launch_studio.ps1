<#
.SYNOPSIS
  Hardened single-click launcher for Viral Factory AI Studio 3.0 desktop shortcut.
  Enforces single-instance mutex, verifies exact API health (`status=="healthy"` AND `version==$ExpectedVersion`),
  detects port-busy conflicts, handles spaces & Turkish Unicode paths safely, and renders an offline diagnostics screen on failure/timeout.
#>
[CmdletBinding()]
param(
  [string]$AppRoot = "$env:LOCALAPPDATA\ViralFactoryAI",
  [int]$ApiPort = 8787,
  [string]$ExpectedVersion = "7.0.0",
  [int]$TimeoutSec = 15,
  [string]$EdgePathOverride = "",
  [string]$DiagnosticsDir = "",
  [string]$MutexName = "Local\ViralFactoryAI_Studio_7_0_Launcher",
  [switch]$SkipStart,
  [switch]$NoWindow,
  [switch]$DiagnosticJson
)

$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Write-OfflineDiagnosticsHtml {
  param(
    [string]$OutDir,
    [string]$ReasonCode,
    [string]$DetailMessage,
    [string]$TargetUrl,
    [string]$RootPath,
    [string]$ObservedVersion = ""
  )
  if (-not (Test-Path -LiteralPath $OutDir)) {
    New-Item -ItemType Directory -Path $OutDir -Force | Out-Null
  }
  $diagHtml = Join-Path $OutDir "offline_diagnostics.html"
  $logDir = Join-Path $RootPath "data\logs"
  $ts = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
  $escDetail = [System.Security.SecurityElement]::Escape($DetailMessage)
  $escRoot = [System.Security.SecurityElement]::Escape($RootPath)
  $escLog = [System.Security.SecurityElement]::Escape($logDir)
  $escObs = [System.Security.SecurityElement]::Escape($ObservedVersion)

  $html = @"
<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Viral Factory AI 7.0 — Çevrimdışı Tanı Ekranı</title>
<style>
  body { margin: 0; background: #0A0B0F; color: #F5F7FB; font-family: 'Segoe UI', system-ui, sans-serif; display: grid; place-items: center; min-height: 100vh; padding: 24px; }
  .card { max-width: 620px; width: 100%; background: #121520; border: 1px solid rgba(255,255,255,0.14); border-radius: 16px; padding: 28px 32px; box-shadow: 0 20px 60px rgba(0,0,0,0.6); }
  .badge { display: inline-block; padding: 4px 10px; border-radius: 999px; background: rgba(232,69,69,0.18); color: #FF7B7B; font-size: 12px; font-weight: 700; letter-spacing: 0.04em; }
  h1 { margin: 12px 0 8px; font-size: 21px; }
  p { color: #B8C2D6; font-size: 14px; line-height: 1.6; }
  pre { background: #0D1018; border: 1px solid rgba(255,255,255,0.1); padding: 12px; border-radius: 10px; color: #DCE4F5; font-size: 12.5px; overflow-x: auto; }
  .actions { display: flex; gap: 10px; margin-top: 18px; flex-wrap: wrap; }
  button { background: #E84545; color: #FFFFFF; border: none; padding: 10px 18px; border-radius: 10px; font-weight: 700; cursor: pointer; }
  button.secondary { background: #232838; color: #F5F7FB; }
</style>
</head>
<body>
  <main class="card" role="main">
    <span class="badge">$ReasonCode</span>
    <h1>Viral Factory AI $ExpectedVersion — Başlatma Doğrulanamadı</h1>
    <p>$escDetail</p>
    <pre>Zaman (UTC): $ts
Hedef Adres: $TargetUrl
Beklenen Sürüm: $ExpectedVersion
Gözlenen Sürüm: $escObs
Çalışma Kökü: $escRoot
Günlük Dizini: $escLog</pre>
    <div class="actions">
      <button type="button" onclick="window.location.href='$TargetUrl'">Yeniden Dene</button>
      <button type="button" class="secondary" onclick="window.location.reload()">Tanı Ekranını Yenile</button>
    </div>
  </main>
</body>
</html>
"@
  [System.IO.File]::WriteAllText($diagHtml, $html, [System.Text.UTF8Encoding]::new($false))
  return $diagHtml
}

function Emit-Result {
  param([hashtable]$Obj, [int]$ExitCode)
  if ($DiagnosticJson) {
    $Obj | ConvertTo-Json -Compress -Depth 4
  }
  exit $ExitCode
}

$createdNew = $false
$mutex = New-Object System.Threading.Mutex($true, $MutexName, [ref]$createdNew)
if (-not $createdNew) {
  $mutex.Dispose()
  Emit-Result @{ ok = $false; status = "SECOND_INSTANCE_DETECTED"; message = "Viral Factory AI Studio zaten çalışıyor."; port = $ApiPort } 10
}

try {
  $url = "http://127.0.0.1:$ApiPort"
  $diagBase = if ($DiagnosticsDir) { $DiagnosticsDir } else { Join-Path $AppRoot "data\diagnostics" }

  # Step 1: Pre-check if port is ALREADY occupied by a healthy expected instance vs foreign service
  function Test-HealthEndpoint {
    param([string]$BaseUrl)
    try {
      $resp = Invoke-WebRequest -Uri "$BaseUrl/api/v1/health" -TimeoutSec 2 -UseBasicParsing -ErrorAction Stop
      $parsed = $resp.Content | ConvertFrom-Json -ErrorAction Stop
      if ($parsed.status -eq "healthy" -and [string]$parsed.version -eq $ExpectedVersion) {
        return @{ state = "HEALTHY_MATCH"; version = [string]$parsed.version; status = [string]$parsed.status }
      }
      return @{ state = "PORT_BUSY_FOREIGN_SERVICE"; version = [string]$parsed.version; status = [string]$parsed.status }
    } catch {
      # Check if TCP port is open even though /api/v1/health failed (foreign HTTP/TCP server!)
      try {
        $tcp = New-Object System.Net.Sockets.TcpClient
        $ar = $tcp.BeginConnect("127.0.0.1", $ApiPort, $null, $null)
        $connected = $ar.AsyncWaitHandle.WaitOne(200, $false) -and $tcp.Connected
        $tcp.Close()
        if ($connected) {
          return @{ state = "PORT_BUSY_FOREIGN_SERVICE"; version = ""; status = "non_vf_listener" }
        }
      } catch { }
      return @{ state = "OFFLINE"; version = ""; status = "" }
    }
  }

  $pre = Test-HealthEndpoint -BaseUrl $url
  if ($pre.state -eq "PORT_BUSY_FOREIGN_SERVICE") {
    $diagFile = Write-OfflineDiagnosticsHtml -OutDir $diagBase -ReasonCode "PORT_BUSY_FOREIGN_SERVICE" `
      -DetailMessage "127.0.0.1:$ApiPort portu başka bir uygulama veya uyumsuz sürüm tarafından kullanılıyor. Güvenlik nedeniyle arayüz açılmadı." `
      -TargetUrl $url -RootPath $AppRoot -ObservedVersion $pre.version
    if (-not $NoWindow) { Start-Process -FilePath $diagFile }
    Emit-Result @{ ok = $false; status = "PORT_BUSY_FOREIGN_SERVICE"; observed_version = $pre.version; diagnostics_html = $diagFile; port = $ApiPort } 3
  }

  if ($pre.state -eq "OFFLINE" -and -not $SkipStart) {
    $startScript = Join-Path $AppRoot "scripts\start.ps1"
    if (Test-Path -LiteralPath $startScript) {
      & $startScript -AppRoot $AppRoot
    }
  }

  $deadline = (Get-Date).AddSeconds([Math]::Max(1, $TimeoutSec))
  $finalProbe = $pre
  while ($finalProbe.state -ne "HEALTHY_MATCH" -and (Get-Date) -lt $deadline) {
    Start-Sleep -Milliseconds 300
    $finalProbe = Test-HealthEndpoint -BaseUrl $url
    if ($finalProbe.state -eq "PORT_BUSY_FOREIGN_SERVICE") {
      $diagFile = Write-OfflineDiagnosticsHtml -OutDir $diagBase -ReasonCode "PORT_BUSY_FOREIGN_SERVICE" `
        -DetailMessage "127.0.0.1:$ApiPort portunda beklenen Viral Factory AI $ExpectedVersion yerine uyumsuz servis yanıt verdi." `
        -TargetUrl $url -RootPath $AppRoot -ObservedVersion $finalProbe.version
      if (-not $NoWindow) { Start-Process -FilePath $diagFile }
      Emit-Result @{ ok = $false; status = "PORT_BUSY_FOREIGN_SERVICE"; observed_version = $finalProbe.version; diagnostics_html = $diagFile; port = $ApiPort } 3
    }
  }

  if ($finalProbe.state -ne "HEALTHY_MATCH") {
    $diagFile = Write-OfflineDiagnosticsHtml -OutDir $diagBase -ReasonCode "STARTUP_TIMEOUT" `
      -DetailMessage "Yerel Kontrol API ($url) $TimeoutSec saniye içinde sağlıklı ('$ExpectedVersion') duruma geçmedi. Lütfen günlükleri inceleyin." `
      -TargetUrl $url -RootPath $AppRoot -ObservedVersion $finalProbe.version
    if (-not $NoWindow) { Start-Process -FilePath $diagFile }
    Emit-Result @{ ok = $false; status = "STARTUP_TIMEOUT"; diagnostics_html = $diagFile; port = $ApiPort } 2
  }

  # Step 2: Prepare WebView / Edge profile directory safely (supports spaces & Turkish Unicode characters!)
  $profileDir = Join-Path $AppRoot "data\studio-webview-profile"
  New-Item -ItemType Directory -Path $profileDir -Force | Out-Null

  # Step 3: Resolve Edge executable cleanly
  if ($EdgePathOverride -eq "__MISSING__") {
    $edge = $null
  } elseif ($EdgePathOverride) {
    $edge = if (Test-Path -LiteralPath $EdgePathOverride) { $EdgePathOverride } else { $null }
  } else {
    $edgeCandidates = @(
      "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
      "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe"
    )
    $edge = $edgeCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
  }

  if (-not $edge) {
    $diagFile = Write-OfflineDiagnosticsHtml -OutDir $diagBase -ReasonCode "EDGE_MISSING" `
      -DetailMessage "Microsoft Edge (msedge.exe) bulunamadı. Stüdyo penceresi için Edge/WebView2 gereklidir; yerel API sağlıklı durumda çalışıyor: $url" `
      -TargetUrl $url -RootPath $AppRoot -ObservedVersion $finalProbe.version
    if (-not $NoWindow) { Start-Process -FilePath $diagFile }
    Emit-Result @{ ok = $false; status = "EDGE_MISSING"; healthy = $true; version = $finalProbe.version; profile_dir = $profileDir; diagnostics_html = $diagFile } 4
  }

  $launchArgs = @(
    "--app=$url",
    "--user-data-dir=`"$profileDir`"",
    "--window-size=1440,920",
    "--class=ViralFactoryAIStudio"
  )

  if (-not $NoWindow) {
    Start-Process -FilePath $edge -ArgumentList $launchArgs
  }

  Emit-Result @{
    ok = $true
    status = "LAUNCHED"
    version = $finalProbe.version
    url = $url
    edge = $edge
    profile_dir = $profileDir
    app_root = $AppRoot
  } 0
}
finally {
  try { $mutex.ReleaseMutex() } catch { }
  $mutex.Dispose()
}
