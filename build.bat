@echo off
rem Builds dist\Tunecard\Tunecard.exe
cd /d "%~dp0"
if not exist .venv py -3.13 -m venv .venv || exit /b 1
.venv\Scripts\python -m pip install -q -r requirements.txt pyinstaller || exit /b 1
.venv\Scripts\python -m PyInstaller --noconfirm --windowed --name Tunecard --collect-all winrt tunecard.pyw
