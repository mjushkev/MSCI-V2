@echo off
set "APP_ROOT=%~dp0"
set "PYTHONPATH=%APP_ROOT%vendor;%APP_ROOT%"
"%APP_ROOT%vendor\python\python.exe" "%APP_ROOT%run.py"
pause