@echo off
set "APP_ROOT=%~dp0"
set "PYTHONPATH=%APP_ROOT%vendor;%APP_ROOT%"
start "MSCI V2" "%APP_ROOT%vendor\python\pythonw.exe" "%APP_ROOT%run.py"
