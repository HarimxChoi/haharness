# haharness installer wrapper (Windows PowerShell 5.1+ and PowerShell 7). Arguments pass through to install.py.
$ErrorActionPreference = "Stop"
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command py -ErrorAction SilentlyContinue }
if (-not $py) { Write-Error "Python 3.11+ not found"; exit 1 }
& $py.Source -B (Join-Path $PSScriptRoot "install.py") @args
exit $LASTEXITCODE
