@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion

set "SCRIPT_DIR=%~dp0"
set "TASK_NAME=WorkBuddyDailyCheckin"

if exist "%SCRIPT_DIR%dist\WorkBuddy签到.exe" (
    set "CMD=\"%SCRIPT_DIR%dist\WorkBuddy签到.exe\""
) else (
    set "PYW=%SCRIPT_DIR%.venv\Scripts\pythonw.exe"
    if not exist "!PYW!" (
        echo [ERROR] WorkBuddy签到.exe not found and virtual environment missing.
        echo Run setup.bat first, or build the exe with scripts\build_exe.bat.
        pause
        exit /b 1
    )
    set "CMD=\"!PYW!\" \"%SCRIPT_DIR%src\main.py\""
)

schtasks /Create /TN "%TASK_NAME%" /TR "%CMD%" /SC DAILY /ST 09:00 /RU "%USERNAME%" /IT /RL LIMITED /F

if "%ERRORLEVEL%"=="0" (
    echo [OK] Task registered - runs daily at 09:00
    echo View: taskschd.msc
    echo Delete: schtasks /Delete /TN "%TASK_NAME%" /F
    echo.
    echo /IT ensures task runs only when user is logged in
    echo PC must be unlocked at runtime
) else (
    echo [FAIL] Run as Administrator
)
pause
