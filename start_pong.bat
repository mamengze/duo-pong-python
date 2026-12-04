@echo off
setlocal
pushd "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3 -m venv ".venv"
    if errorlevel 1 goto failed
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto failed
)
if "%1"=="--public" (
    ".venv\Scripts\python.exe" -X utf8 -B public_host.py
) else (
    ".venv\Scripts\python.exe" -X utf8 -B server.py --open
)
if errorlevel 1 goto failed
popd
exit /b 0
:failed
echo Could not start. Check that Python 3 and the project dependencies are installed.
pause
popd
exit /b 1
