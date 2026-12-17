@echo off
chcp 65001 >nul
cd /d %~dp0
set PYTHONIOENCODING=utf-8
if not exist results mkdir results
echo Day 3 scenarios (free tier: 20 calls/day)
echo    - safety
python project.py --case safety > results\console_safety.txt 2>&1
echo    - legal
python project.py --case legal > results\console_legal.txt 2>&1
echo    - angry
python project.py --case angry > results\console_angry.txt 2>&1
echo.
echo Done. Tell Claude: day finished.
pause
