@echo off
rem Started by Windows when this PC is logged on (Task Scheduler task "Seakuda Production").
rem Keeps Seakuda running: if it ever stops, it starts again after 10 seconds.
title Seakuda Production (keeps running)
cd /d "%~dp0"
:loop
netstat -ano | findstr /r /c:":8080 .*LISTENING" >nul && (
  echo Seakuda is already running - checking again in 30 seconds...
  timeout /t 30 /nobreak >nul
  goto loop
)
python app.py --no-window
echo.
echo Seakuda stopped - starting it again in 10 seconds. Close this window to stop it for good.
timeout /t 10 /nobreak >nul
goto loop
