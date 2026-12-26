@echo off
REM One-time setup on Windows. Run from the project folder: double-click laptop\setup.bat
cd /d "%~dp0.."
where python >nul 2>nul || (echo Python is not installed. Get Python 3.12 from https://www.python.org/downloads/ and tick "Add python.exe to PATH". & pause & exit /b 1)
python -m venv .venv || (echo Could not create the virtual environment. & pause & exit /b 1)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements-engine.txt || (echo Package install failed. & pause & exit /b 1)
if not exist .env (
  copy laptop\env.example .env >nul
  echo.
  echo Created .env - open it in Notepad and paste your Neon connection string after DATABASE_URL=
  notepad .env
)
echo.
echo Setup done. Now double-click laptop\start.bat
pause
