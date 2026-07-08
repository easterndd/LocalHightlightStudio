$ErrorActionPreference = "Stop"
$env:LICENSE_DEV_SKIP = "on"
Set-Location (Join-Path $PSScriptRoot "..\backend")
python -m uvicorn app.main:app --host 127.0.0.1 --port 8765
