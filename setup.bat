@echo off
title Southwest Fare Intelligence Suite v3.0.0 — Setup
color 0B

echo.
echo ============================================================
echo   SOUTHWEST FARE INTELLIGENCE SUITE v3.0.0
echo   One-Click Setup (Windows)
echo ============================================================
echo.

:: Check Python
python --version >nul 2>&1
if errorlevel 1 (
    echo   ERROR: Python not found. Install Python 3.11+ from python.org
    pause & exit /b 1
)
echo   [OK] Python found

:: Create venv if not exists
if not exist "venv\" (
    echo   Creating virtual environment...
    python -m venv venv
)
echo   [OK] Virtual environment ready

:: Activate and install
call venv\Scripts\activate.bat
echo   Installing requirements...
pip install --upgrade pip --quiet
pip install -r requirements.txt --quiet
echo   [OK] Requirements installed

:: Create directories
if not exist "data"      mkdir data
if not exist "logs"      mkdir logs
if not exist "templates" mkdir templates

:: Copy .env if not exists
if not exist ".env" (
    copy .env.example .env >nul
    echo   [OK] .env created from .env.example — edit it with your settings
) else (
    echo   [OK] .env already exists
)

echo.
echo ============================================================
echo   Setup Complete!
echo ============================================================
echo.
echo   Start the app:    python main.py
echo   Create a client:  python create_client.py create --name "Client" --tier business
echo   Run batch CLI:    python main.py --batch
echo   Multi-date CLI:   python main.py --multi-date BOS MDW next_7_days
echo.
echo   Dashboard:  http://localhost:5000
echo   API Docs:   http://localhost:8000/docs
echo.
pause
