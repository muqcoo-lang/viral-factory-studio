<#
.SYNOPSIS
  Authorized Windows Authenticode code-signing pipeline for Viral Factory AI Studio release binaries.
  Requires a genuine code-signing certificate (PFX or Windows Certificate Store thumbprint / Azure Trusted Signing).
  NEVER fabricates signatures or generates untrusted self-signed certs for commercial release.
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)]
  [string[]]$TargetFiles,

  [string]$Thumbprint = "",
  [string]$PfxPath = "",
  [string]$PfxPasswordEnvVar = "VF_SIGN_PFX_PASSWORD",
  [string]$TimestampUrl = "http://timestamp.digicert.com",
  [switch]$VerifyOnly
)

$ErrorActionPreference = "Stop"

function Find-SignTool {
  $candidates = @(
    Get-Command signtool.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
    Get-ChildItem -Path "${env:ProgramFiles(x86)}\Windows Kits\10\bin" -Recurse -Filter "signtool.exe" -ErrorAction SilentlyContinue |
      Where-Object { $_.FullName -match "\\x64\\signtool\.exe$" } |
      Sort-Object FullName -Descending |
      Select-Object -First 1 -ExpandProperty FullName
  ) | Where-Object { $_ -and (Test-Path -LiteralPath $_) }
  return $candidates | Select-Object -First 1
}

$results = @()

foreach ($file in $TargetFiles) {
  if (-not (Test-Path -LiteralPath $file)) {
    throw "İmzalanacak dosya bulunamadı: $file"
  }
  $resolved = (Resolve-Path -LiteralPath $file).Path

  if (-not $VerifyOnly) {
    if (-not $Thumbprint -and -not $PfxPath) {
      throw "Yetkili kod imzalama sertifikası gerekli (-Thumbprint veya -PfxPath). Sertifika olmadan imzalı paket üretilemez."
    }
    $signtool = Find-SignTool
    if (-not $signtool) {
      throw "Windows SDK signtool.exe bulunamadı. Windows 10/11 SDK Signing Tools kurulu olmalıdır."
    }

    $args = @("sign", "/fd", "SHA256", "/tr", $TimestampUrl, "/td", "SHA256")
    if ($Thumbprint) {
      $args += @("/sha1", $Thumbprint)
    } else {
      $pwd = [Environment]::GetEnvironmentVariable($PfxPasswordEnvVar)
      if (-not $pwd) {
        throw "PFX parolası ortam değişkeninde ($PfxPasswordEnvVar) tanımlı değil."
      }
      $args += @("/f", $PfxPath, "/p", $pwd)
    }
    $args += $resolved

    & $signtool @args
    if ($LASTEXITCODE -ne 0) {
      throw "signtool.exe başarısız oldu (exit=$LASTEXITCODE): $resolved"
    }
  }

  $sig = Get-AuthenticodeSignature -LiteralPath $resolved
  $results += [PSCustomObject]@{
    File = $resolved
    Status = $sig.Status.ToString()
    SignerSubject = if ($sig.SignerCertificate) { $sig.SignerCertificate.Subject } else { $null }
    TimeStamper = if ($sig.TimeStamperCertificate) { $sig.TimeStamperCertificate.Subject } else { $null }
    SignedValid = ($sig.Status -eq "Valid")
  }
}

$results | ConvertTo-Json -Depth 4
if ($results | Where-Object { -not $_.SignedValid }) {
  exit 2
}
exit 0
