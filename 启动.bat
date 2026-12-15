@echo off
cd /d "%~dp0src"
setlocal

set "PY=python"
where python >nul 2>nul
if errorlevel 1 set "PY=py"

if "%~1"=="" goto :qa
if "%~1"=="1" goto :qa
if "%~1"=="2" goto :admin
if "%~1"=="3" goto :eval
if "%~1"=="cite" goto :cite
if "%~1"=="ask" goto :ask
if "%~1"=="check" goto :check

echo Usage: start.bat [1^|2^|3^|ask^|cite^|check]
echo   1   QA page (default)
echo   2   knowledge base admin
echo   3   offline evaluation
echo   cite audit answer citations (offline)
echo   ask CLI question, e.g. start.bat ask why-threshold-0-92
pause
exit /b 1

:qa
if not exist index.json (
    echo index.json missing, building index...
    "%PY%" build_index.py
    if errorlevel 1 goto :fail
)
echo QA page:       http://127.0.0.1:8765
echo Run dashboard: http://127.0.0.1:8765/runs
echo Stop: Ctrl+C
start "" cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:8765"
"%PY%" web_ui.py
goto :end

:admin
if not exist index.json (
    echo index.json missing, building index...
    "%PY%" build_index.py
    if errorlevel 1 goto :fail
)
echo KB admin: http://127.0.0.1:8766
echo Stop: Ctrl+C
start "" cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:8766"
"%PY%" kb_admin.py
goto :end

:eval
"%PY%" rerun_all.py
goto :end

:cite
"%PY%" citation_check.py
goto :end

:ask
shift
set "Q="
:askloop
if "%~1"=="" goto :askrun
set "Q=%Q% %~1"
shift
goto :askloop

:askrun
if "%Q%"=="" (
    echo Example: start.bat ask why-threshold-0-92
    pause
    exit /b 1
)
"%PY%" ask.py %Q%
goto :end

:check
"%PY%" --version
if exist index.json (echo index: ready) else (echo index: missing, will build on first run)
pause
exit /b 0

:fail
echo Startup failed. See output above.
pause
exit /b 1

:end
pause
