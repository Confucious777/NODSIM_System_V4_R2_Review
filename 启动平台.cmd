@echo off
setlocal
cd /d "%~dp0"
set "PYCMD=%~dp0runtime\python.exe"
if not exist "%PYCMD%" set "PYCMD=%~dp0.venv\Scripts\python.exe"
if not exist "%PYCMD%" set "PYCMD=python"
"%PYCMD%" -X utf8 scripts\control.py start --open %*
if errorlevel 1 pause
