@echo off
cd /d "%~dp0"
py -m pip install -r requisitos.txt
if errorlevel 1 goto fim
py light.py teste
:fim
pause
