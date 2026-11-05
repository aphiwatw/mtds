@echo off
REM MTDS - production launcher for Windows
REM Usage:
REM   serve.bat                  start with defaults (threads=16)
REM   serve.bat --threads 32     bump threads for higher concurrency

setlocal enableextensions
cd /d "%~dp0"

REM ---- 1. virtual environment --------------------------------------------------
if exist ".venv\Scripts\activate.bat" (
    call ".venv\Scripts\activate.bat"
) else (
    echo ERROR: No .venv found. Run setup.bat first.
    pause
    exit /b 1
)

REM ---- 2. dependency check -----------------------------------------------------
python -c "import waitress" >nul 2>&1
if errorlevel 1 (
    echo ERROR: Waitress is missing. Install dependencies before starting the service.
    echo For offline installation, use:
    echo   python -m pip install --no-index --find-links=wheelhouse -r requirements.txt
    exit /b 1
)

REM ---- 3. defaults (0.0.0.0 = reachable from other PCs on the LAN) -------------
if "%MTDS_HOST%"=="" set "MTDS_HOST=0.0.0.0"
if "%MTDS_PORT%"=="" set "MTDS_PORT=5000"
set "THREADS=16"

REM ---- 4. read .env (host/port only) -------------------------------------------
if exist ".env" (
    for /f "usebackq tokens=1,* delims==" %%A in (".env") do (
        if /i "%%A"=="MTDS_HOST" set "MTDS_HOST=%%B"
        if /i "%%A"=="MTDS_PORT" set "MTDS_PORT=%%B"
    )
)

REM ---- 5. command-line overrides -----------------------------------------------
if /i "%~1"=="--threads" (
    if not "%~2"=="" set "THREADS=%~2"
)

REM ---- 6. quick backend self-test ---------------------------------------------
REM Show which backend the app will use so the operator can spot an
REM accidentally-fixture deployment vs a real Oracle one. The block is
REM resilient: any failure (missing .env, no oracledb, etc.) just prints
REM "unknown" rather than blocking startup.
for /f "tokens=*" %%B in ('python -c "from app.config import Config; print(getattr(Config,'DATA_BACKEND','fixture'))" 2^>nul') do set "BACKEND=%%B"
if "%BACKEND%"=="" set "BACKEND=unknown"

REM ---- 7. show config and bind addresses ---------------------------------------
echo.
echo Lumentum LITEVIEW - production mode
echo   Bind Host:   %MTDS_HOST%
echo   Port:        %MTDS_PORT%
echo   Threads:     %THREADS%
echo   Backend:     %BACKEND%
echo   Server:      waitress
echo.
echo Access from this PC:
echo   http://localhost:%MTDS_PORT%
echo.
echo Access from another PC on the LAN:
echo   http://YOUR_PC_IP:%MTDS_PORT%
echo.
echo Ctrl+C to stop.
echo.

REM ---- 8. launch waitress ------------------------------------------------------
REM --call uses the create_app() factory pattern; --asyncore-use-poll improves
REM socket handling on Windows under load (recommended by waitress).
python -m waitress ^
    --host=%MTDS_HOST% ^
    --port=%MTDS_PORT% ^
    --threads=%THREADS% ^
    --asyncore-use-poll ^
    --call app:create_app

set "RC=%ERRORLEVEL%"
endlocal & exit /b %RC%
