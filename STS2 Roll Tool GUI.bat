@echo off
setlocal
cd /d "%~dp0"

set "VENV=%~dp0.venv"

if exist "%VENV%\Scripts\pythonw.exe" (
  "%VENV%\Scripts\pythonw.exe" -m sts2_roll_tool.gui
  exit /b
)

if exist "%VENV%\Scripts\python.exe" (
  "%VENV%\Scripts\python.exe" -m sts2_roll_tool.gui
  exit /b
)

pythonw -m sts2_roll_tool.gui 2>nul && exit /b
python -m sts2_roll_tool.gui
