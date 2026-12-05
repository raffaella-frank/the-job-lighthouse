@echo off
rem Runs a search without the web page (e.g. for the Windows Task Scheduler).
rem Results appear on the web page afterwards.
cd /d "%~dp0"
".venv\Scripts\python.exe" job_search.py %*