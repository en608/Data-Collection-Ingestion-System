@echo off
setlocal DisableDelayedExpansion
set "LAUNCHER=%~dp0scripts\windows\manage.ps1"
set "PS_EXE=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%PS_EXE%" (
  echo Windows PowerShell 5.1 was not found.
  pause
  exit /b 1
)
if not exist "%LAUNCHER%" (
  echo Launcher missing. Extract the entire ZIP before running this file.
  pause
  exit /b 1
)
"%PS_EXE%" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%LAUNCHER%" -Action Status %*
set "LAUNCH_EXIT=%ERRORLEVEL%"
echo.
if not "%LAUNCH_EXIT%"=="0" echo Operation failed. Review the message above.
echo This window can be closed. Local services keep their current state.
pause
exit /b %LAUNCH_EXIT%
