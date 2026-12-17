@echo off
chcp 65001 >nul
cd /d %~dp0
set PYTHONIOENCODING=utf-8
if not exist results mkdir results
echo [1/4] collecting environment info
(
  powershell -NoProfile -Command "'OS: ' + (Get-CimInstance Win32_OperatingSystem).Caption; 'CPU: ' + (Get-CimInstance Win32_Processor).Name; 'RAM: ' + [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory/1GB,1) + ' GB'; 'GPU: ' + ((Get-CimInstance Win32_VideoController).Name -join ', ')"
  python --version
  python -m pip show langgraph langchain langchain-core langchain-google-genai langchain-community fastmcp pymupdf pydantic | findstr /B "Name Version"
) > results\env.txt 2>&1
echo [2/4] offline tests
python test_server.py > results\console_test_server.txt 2>&1
python test_graph.py > results\console_test_graph.txt 2>&1
echo [3/4] real model scenarios (takes a few minutes)
for %%c in (neutral anxious angry request duplicate safety legal policy missing unknown) do (
  echo    - %%c
  python project.py --case %%c > results\console_%%c.txt 2>&1
)
echo [4/4] changed DB + reject case
python project.py --case neutral --db data\system_db_after.json > results\console_neutral_after.txt 2>&1
python project.py --case request --decision reject > results\console_request_reject.txt 2>&1
echo.
echo Done. Check the results folder.
pause
