@echo off
REM One-click install/repair/start for an isolated copy.
REM Refuses on a production tree (PRODUCTION.flag); see ops\deploy\install.ps1.
setlocal
cd /d "%~dp0"
if exist "%~dp0PRODUCTION.flag" goto :prod
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0ops\deploy\install.ps1" %*
set "RC=%ERRORLEVEL%"
goto :done
:prod
echo [production] install.bat is for isolated copies only, refusing.
set "RC=2"
:done
pause
endlocal & exit /b %RC%
