@echo off
rem Double-click launcher for install-windows.ps1.
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-windows.ps1" %*
set "RC=%ERRORLEVEL%"
if "%~1"=="" (
  echo.
  if not "%RC%"=="0" echo Finished with problems - see the output above.
  pause
)
exit /b %RC%
