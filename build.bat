@echo off
title Build Stock Scanner IBKR v6.1
cd /d "%~dp0"
python -m pip install -r requirements-desktop.txt -r requirements-build.txt --quiet
python -m PyInstaller --noconfirm --onefile --windowed --name "StockScannerIBKR_v6_1" --collect-all customtkinter --collect-data tzdata app.py
copy /y .env.example dist\.env.example >nul
echo Done! Check dist\StockScannerIBKR_v6_1.exe
echo Put your .env (copied from .env.example) NEXT TO the .exe - the database and cache are stored there too.
pause
