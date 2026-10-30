@echo off
REM MTDS - one-shot setup for Windows.
REM Creates a virtualenv, installs dependencies, and seeds a .env file.
setlocal
cd /d "%~dp0"

set "PY=python"
where py >nul 2>&1 && set "PY=py -3"

echo ^>^> Creating virtual environment (.venv) ...
%PY% -m venv .venv
if errorlevel 1 goto :error

call .venv\Scripts\activate.bat

echo ^>^> Upgrading pip ...
python -m pip install --upgrade pip >nul

echo ^>^> Installing dependencies ...
pip install -r requirements.txt
if errorlevel 1 goto :error

if not exist ".env" (
  echo ^>^> Creating .env from .env.example ^(edit it to add DB credentials^) ...
  copy /y ".env.example" ".env" >nul
) else (
  echo ^>^> .env already exists - leaving it untouched.
)

echo.
echo Setup complete.
echo   1^) Edit .env to set MTDS_DATA_BACKEND and ^(for live data^) MTDS_ORACLE_* credentials.
echo   2^) Start the app by double-clicking serve.bat ^(or run: serve.bat^).
goto :eof

:error
echo.
echo Setup FAILED. See the messages above.
exit /b 1
