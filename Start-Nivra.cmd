@echo off
setlocal
cd /d "%~dp0"
if not exist "start.py" (
  echo Open the Nivra backend folder containing start.py.
  pause
  exit /b 1
)
where py >nul 2>nul
if not errorlevel 1 (
  py -3.12 -V >nul 2>nul
  if not errorlevel 1 goto py312
)
where python >nul 2>nul
if errorlevel 1 (
  echo Install Python 3.12 with the Python launcher and reopen VS Code.
  pause
  exit /b 1
)
python start.py
goto finish
:py312
py -3.12 start.py
:finish
if errorlevel 1 (
  echo See the error above. You can retry this command after fixing it.
  pause
  exit /b 1
)
endlocal
