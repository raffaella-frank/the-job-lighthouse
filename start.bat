@echo off
cd /d "%~dp0"
title The Job Lighthouse - keep this window open while you use the page
if not exist ".venv\Scripts\python.exe" (
    echo  The Job Lighthouse is not installed yet - please double-click install.bat first.
    pause
    exit /b 1
)
echo  The Job Lighthouse is starting - your browser opens in a moment.
echo  Keep this window open while you use the page. Closing it stops The Job Lighthouse.
".venv\Scripts\python.exe" -m streamlit run app.py