<#
.SYNOPSIS
    Portable Windows setup script for the Autonomous Research & Intelligence Engine.
#>
$ErrorActionPreference = "Stop"

Write-Host "=== Autonomous Research Agent Setup ===" -ForegroundColor Cyan

$hasUv = [bool](Get-Command uv -ErrorAction SilentlyContinue)

if (-not (Test-Path ".venv")) {
    if ($hasUv) {
        Write-Host "Creating .venv with uv (Python 3.12, seeded with pip)..."
        uv venv --python 3.12 --seed .venv
    } else {
        Write-Host "Creating .venv with python..."
        python -m venv .venv
    }
}

Write-Host "Installing Python dependencies..."
if ($hasUv) {
    uv pip install --python .\.venv\Scripts\python.exe -r requirements.txt
} else {
    .\.venv\Scripts\python.exe -m pip install --upgrade pip
    .\.venv\Scripts\pip.exe install -r requirements.txt
}

Write-Host "Installing Playwright Chromium..."
.\.venv\Scripts\playwright.exe install chromium

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env from .env.example. Please configure SARVAM_API_KEY, SARVAM_MODEL, and optional DATABASE_URL." -ForegroundColor Yellow
}

Write-Host "Applying database migrations..."
.\.venv\Scripts\alembic.exe upgrade head

Write-Host "Setup complete! Run .\scripts\start.ps1 to launch the application." -ForegroundColor Green
