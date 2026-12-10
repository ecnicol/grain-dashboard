@echo off
setlocal
title Grain Dashboard
REM Double-click to start the Grain Dashboard on Windows.
REM This window stays open and tells you what went wrong if something fails.

cd /d "%~dp0"
echo Grain Dashboard
echo Folder: %CD%
echo.

REM --- 1. Opened from inside the zip? ---------------------------------------
echo "%CD%" | findstr /i /l /c:".zip" >nul
if not errorlevel 1 (
    echo PROBLEM: It looks like this was opened from inside the zip file.
    echo.
    echo Fix: close this window, right-click grain_dashboard.zip, choose
    echo "Extract All...", then open the extracted folder and double-click
    echo run_app.bat there.
    goto :fail
)
if not exist "Home.py" (
    echo PROBLEM: Home.py isn't in this folder. Make sure run_app.bat is inside
    echo the grain_dashboard folder together with the other files.
    goto :fail
)

REM --- 2. Find Python -------------------------------------------------------
set "PY="
py -3 --version >nul 2>&1 && set "PY=py -3"
if not defined PY (
    python --version >nul 2>&1 && set "PY=python"
)
if not defined PY (
    echo PROBLEM: Python was not found.
    echo.
    echo Fix:
    echo   1. Go to https://www.python.org/downloads/ and download Python 3.12 or newer.
    echo   2. Run the installer and TICK "Add python.exe to PATH" on the first screen.
    echo   3. Close this window and double-click run_app.bat again.
    echo.
    echo Note: if typing "python" opens the Microsoft Store, that is only a shortcut,
    echo not real Python. Install it from python.org as above.
    goto :fail
)
echo Using Python:
%PY% --version
echo.

REM --- 3. First run: create the private Python environment and install packages --
if not exist ".venv\Scripts\python.exe" (
    echo First run: installing what the app needs. This takes a few minutes...
    %PY% -m venv .venv
    if errorlevel 1 (
        echo PROBLEM: couldn't create the .venv folder.
        goto :fail
    )
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo PROBLEM: installing packages failed. Check your internet connection,
        echo then delete the .venv folder and try again.
        rmdir /s /q .venv
        goto :fail
    )
)

if not exist secrets.yaml copy secrets.example.yaml secrets.yaml >nul

REM --- 4. Start --------------------------------------------------------------
echo.
echo Starting... your browser should open at http://localhost:8501
echo Leave this window open while you use the app. Close it to stop the app.
echo.
".venv\Scripts\python.exe" -m streamlit run Home.py
echo.
echo The app stopped.
goto :end

:fail
echo.
echo ---------------------------------------------------------------
echo If you're stuck, copy the text in this window and send it to Claude.
:end
pause
