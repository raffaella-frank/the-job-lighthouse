@echo off
setlocal
cd /d "%~dp0"
title The Job Lighthouse - installation
echo.
echo  Installing The Job Lighthouse ...
echo.

rem --- find Python (the "py" launcher comes with python.org installers) ---
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY goto nopython
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul || goto oldpython

rem --- private Python environment in the subfolder .venv ---
if not exist ".venv\Scripts\python.exe" (
    echo  Creating the Python environment ...
    %PY% -m venv .venv || goto failed
)
echo  Installing the required packages - this takes a few minutes ...
rem very new Python versions may lack a ready-made PyYAML package: then build its pure-Python version (no C compiler needed)
set "PYYAML_FORCE_LIBYAML=0"
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto failed

echo.
call create_shortcut.bat
echo.
echo  Done! Start The Job Lighthouse with a double-click on the desktop shortcut "The Job Lighthouse" (or on start.bat)
echo.
pause
exit /b 0

:nopython
echo  Python was not found.
echo  Please install Python 3.10 or newer from https://www.python.org/downloads/
echo  and tick "Add python.exe to PATH" during the installation. Then run install.bat again.
echo.
pause
exit /b 1

:oldpython
echo  Python 3.10 or newer was not found. Please install it from https://www.python.org/downloads/
echo  and tick "Add python.exe to PATH" during the installation. Then run install.bat again.
echo.
pause
exit /b 1

:failed
echo.
echo  Something went wrong during the installation - see the messages above.
echo  Check your internet connection and run install.bat again.
echo.
pause
exit /b 1