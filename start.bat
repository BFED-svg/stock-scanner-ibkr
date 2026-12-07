@echo off
title Stock Scanner IBKR v6.1 (Global $50B+)
cd /d "%~dp0"
python -c "import yfinance, customtkinter, google.genai, dotenv, defusedxml, matplotlib, lxml" >nul 2>&1
if errorlevel 1 (
    echo Installing required libraries...
    python -m pip install -r requirements-desktop.txt --quiet
)
if not exist .env (
    copy .env.example .env >nul
    echo Created .env - open it and paste your GEMINI_API_KEY.
)
echo Starting Stock Scanner IBKR v6.1...
python app.py
pause
