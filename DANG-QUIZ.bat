@echo off
chcp 65001 >nul
set PYTHONUTF8=1
python "%~dp0publish.py" %1
pause
