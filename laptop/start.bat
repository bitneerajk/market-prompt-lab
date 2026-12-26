@echo off
REM Starts the NSE engine. Keep this window open during market hours (09:15-15:30 IST).
cd /d "%~dp0.."
if not exist .venv (echo Run laptop\setup.bat first. & pause & exit /b 1)
call .venv\Scripts\activate.bat
title Market Prompt Lab - NSE engine
python -m engine.local_loop
pause
