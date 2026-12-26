@echo off
REM Optional: start the NSE engine automatically when you log in to Windows.
schtasks /create /tn "MarketPromptLab NSE" /tr "\"%~dp0start.bat\"" /sc onlogon /rl limited /f && echo Auto-start is ON. Remove it with laptop\autostart_off.bat
pause
