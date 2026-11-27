@echo off
REM Builds installer\Output\MatrixDeck-Setup-<version>.exe (installs MatrixDeck into Program Files).
REM Needs Python 3.10+ for the build only; the installed app does not need Python.
setlocal
cd /d "%~dp0"
set "BUILD=%LOCALAPPDATA%\MatrixDeckBuild"
set "VPY=%BUILD%\venv\Scripts\python.exe"
if exist "%VPY%" goto :havevenv
echo Creating build environment in %BUILD% ...
where py >nul 2>nul && (py -3 -m venv "%BUILD%\venv") || (python -m venv "%BUILD%\venv")
if not exist "%VPY%" goto :nopython
:havevenv
"%VPY%" "%~dp0installer\build_installer.py" || goto :fail
echo.
pause
exit /b 0
:nopython
echo Python 3.10+ is needed to build. Install it from python.org (tick "Add python.exe to PATH") and try again.
pause
exit /b 1
:fail
echo.
echo Build failed - see the messages above.
pause
exit /b 1
