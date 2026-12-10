# SMC Studio Başlatıcı (Backend + Derlenmiş Frontend @ http://127.0.0.1:8000)
$ErrorActionPreference = "Stop"
$env:PYTHONPATH = $PSScriptRoot
$env:SMC_CREDIT = "0"

Write-Host "SMC Studio başlatılıyor -> http://127.0.0.1:8000" -ForegroundColor Cyan
& "$PSScriptRoot\.venv\Scripts\python.exe" -m uvicorn app.backend.main:app --host 127.0.0.1 --port 8000
