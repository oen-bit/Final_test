@echo off
chcp 65001 >nul
cd /d %~dp0
set PYTHONIOENCODING=utf-8
if not exist results mkdir results
echo Core scenarios only (fewer API calls)
for %%c in (neutral anxious request safety) do (
  echo    - %%c
  python project.py --case %%c > results\console_%%c.txt 2>&1
)
echo    - neutral_after
python project.py --case neutral --db data\system_db_after.json > results\console_neutral_after.txt 2>&1
echo.
echo Done. Check the results folder.
pause
