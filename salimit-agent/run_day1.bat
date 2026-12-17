@echo off
chcp 65001 >nul
cd /d %~dp0
set PYTHONIOENCODING=utf-8
if not exist results mkdir results
echo Day 1 scenarios (free tier: 20 calls/day)
echo    - neutral
python project.py --case neutral > results\console_neutral.txt 2>&1
echo    - anxious
python project.py --case anxious > results\console_anxious.txt 2>&1
echo.
echo Done. Tell Claude: day finished.
pause
