<#
.SYNOPSIS
    Start the Autonomous Research & Intelligence Engine (FastAPI + Web Dashboard).
#>
$ErrorActionPreference = "Stop"

if (-not (Test-Path ".venv\Scripts\uvicorn.exe")) {
    Write-Error "Virtual environment not found. Run .\scripts\setup.ps1 first."
}

Write-Host "Starting Autonomous Research Agent at http://127.0.0.1:8000 ..." -ForegroundColor Cyan
.\.venv\Scripts\uvicorn.exe backend.main:app --host 127.0.0.1 --port 8000
