@echo off
schtasks /delete /tn "MarketPromptLab NSE" /f && echo Auto-start is OFF.
pause
