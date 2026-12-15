@echo off
title Seakuda Production
cd /d "%~dp0"
python --version >nul 2>&1 || (
  echo Python is not installed. Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  pause & exit /b
)
python -c "import flask, openpyxl, waitress, zxingcpp, PIL, cheroot, cryptography, pillow_heif" >nul 2>&1 || (
  echo Installing required components...
  python -m pip install --user -r requirements.txt || (pause & exit /b)
)
python app.py --no-window %*
pause
