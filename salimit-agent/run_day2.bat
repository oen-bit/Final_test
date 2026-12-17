@echo off
chcp 65001 >nul
cd /d %~dp0
set PYTHONIOENCODING=utf-8
if not exist results mkdir results
echo Day 2 scenarios (free tier: 20 calls/day)
echo    - neutral_after
python project.py --case neutral --db data\system_db_after.json > results\console_neutral_after.txt 2>&1
echo    - request
python project.py --case request > results\console_request.txt 2>&1
echo.
echo Done. Tell Claude: day finished.
pause
