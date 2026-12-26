@echo off
rem Tunecard installer
set "TARGET=%LOCALAPPDATA%\Programs\Tunecard"
set "SOURCE=%~dp0Tunecard"
if not exist "%SOURCE%\Tunecard.exe" set "SOURCE=%~dp0dist\Tunecard"
if not exist "%SOURCE%\Tunecard.exe" (
  echo Tunecard.exe was not found. Extract the whole zip first, or run build.bat.
  pause
  exit /b 1
)
taskkill /im Tunecard.exe /f >nul 2>&1
timeout /t 2 /nobreak >nul
xcopy "%SOURCE%" "%TARGET%" /e /i /y /q >nul || (echo Copy failed. & pause & exit /b 1)
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Programs')+'\Tunecard.lnk'); $s.TargetPath=$env:TARGET+'\Tunecard.exe'; $s.Save()"
"%TARGET%\Tunecard.exe" --autostart
start "" "%TARGET%\Tunecard.exe"
echo Installed. The card is on your desktop; you can also find "Tunecard" in the Start menu.
pause
