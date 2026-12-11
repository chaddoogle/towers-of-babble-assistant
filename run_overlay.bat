@echo off
cd /d "%~dp0"
py -m tob_assistant %*
if errorlevel 1 pause
