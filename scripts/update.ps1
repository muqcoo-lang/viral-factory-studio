<#
.SYNOPSIS
  Safe update script: creates mandatory pre-update DB backup, verifies migrations, and checks workflow integrity.
#>
[CmdletBinding()]
param(
  [string]$AppRoot = "$env:LOCALAPPDATA\ViralFactoryAI"
)

$ErrorActionPreference = 'Stop'
Write-Output "=== Pre-Update Backup ==="
$backupJson = & (Join-Path $AppRoot "scripts\backup.ps1") -AppRoot $AppRoot
Write-Output "Backup created: $backupJson"

Write-Output "=== Running Alembic Migrations ==="
Set-Location $AppRoot
& (Join-Path $AppRoot "runtime\venv\Scripts\alembic.exe") upgrade head
if ($LASTEXITCODE -ne 0) {
  throw "Migration failed! Restore immediately using scripts/restore.ps1 with the backup above."
}

Write-Output "=== Validating n8n Workflows ==="
& (Join-Path $AppRoot "runtime\venv\Scripts\python.exe") -c @"
import json
from pathlib import Path
wdir = Path(r'$AppRoot') / 'workflows' / 'n8n'
files = sorted(wdir.glob('WF*.json'))
for f in files:
    data = json.loads(f.read_text(encoding='utf-8'))
    assert 'nodes' in data and 'connections' in data, f'Invalid workflow {f.name}'
print(f'Validated {len(files)} n8n workflow definitions.')
"@
Write-Output "Update checks completed safely."
