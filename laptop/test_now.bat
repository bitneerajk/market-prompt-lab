@echo off
REM Runs one NSE read right now (works outside market hours too) to check everything is set up.
cd /d "%~dp0.."
call .venv\Scripts\activate.bat
python -m engine.local_loop --once
pause
