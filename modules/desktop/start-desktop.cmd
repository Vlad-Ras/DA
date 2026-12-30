@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if not exist "node_modules\.bin\vite.cmd" (
  echo Installing desktop dependencies...
  call npm install
  if errorlevel 1 (
    echo ERROR: Could not install desktop dependencies.
    pause
    exit /b 1
  )
)
echo Starting DA Desktop...
call npm run dev
if errorlevel 1 (
  echo ERROR: Desktop application stopped with an error.
  pause
)
endlocal
