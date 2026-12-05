@echo off
rem Creates a "The Job Lighthouse" shortcut with the lighthouse logo on the desktop.
rem Run it again if you move this folder somewhere else.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$d = (Get-Location).Path; $s = (New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop') + '\The Job Lighthouse.lnk');" ^
  "$s.TargetPath = Join-Path $d 'start.bat'; $s.WorkingDirectory = $d; $s.IconLocation = (Join-Path $d 'assets\job_lighthouse.ico') + ',0';" ^
  "$s.WindowStyle = 7; $s.Description = 'Start The Job Lighthouse'; $s.Save()"
if errorlevel 1 (
    echo  The desktop shortcut could not be created - you can still start the app with start.bat.
) else (
    echo  Desktop shortcut "The Job Lighthouse" created.
)
