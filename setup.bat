@echo off
REM One-time setup: creates a private Python environment and installs dependencies.
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
%PY% -m venv .venv || goto :err
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r requirements.txt || goto :err
echo.
echo Setup complete. Start MatrixDeck with run.bat
pause
exit /b 0
:err
echo Setup failed. Install Python 3.10+ from python.org (tick "Add python.exe to PATH") and try again.
pause
exit /b 1
