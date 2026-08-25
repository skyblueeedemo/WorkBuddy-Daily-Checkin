@echo off
chcp 65001 >nul
setlocal

echo ========================================
echo  WorkBuddy Daily Checkin - Setup
echo ========================================
echo.

if exist "%~dp0.venv\Scripts\python.exe" (
    echo [OK] venv already exists
    goto :install
)

echo [1/3] Checking Python...
where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found in PATH.
    echo Please install Python 3.8+ and add to PATH.
    pause
    exit /b 1
)
echo [OK] Python found

echo.
echo [2/3] Creating virtual environment...
python -m venv "%~dp0.venv"
if errorlevel 1 (
    echo [ERROR] Failed to create venv
    pause
    exit /b 1
)
echo [OK] venv created

:install
echo.
echo [3/3] Installing dependencies...

rem Install core packages
"%~dp0.venv\Scripts\pip.exe" install -r "%~dp0requirements.txt"
if errorlevel 1 (
    echo [ERROR] Failed to install core packages
    pause
    exit /b 1
)

rem Try winrt first (Python 3.8-3.11 only), fallback to rapidocr
echo.
echo Installing OCR backend...
"%~dp0.venv\Scripts\pip.exe" install winrt >nul 2>&1
if errorlevel 1 (
    echo [INFO] winrt not available (requires Python 3.8-3.11)
    echo [INFO] Installing rapidocr-onnxruntime as fallback...
    "%~dp0.venv\Scripts\pip.exe" install rapidocr-onnxruntime
    if errorlevel 1 (
        echo [WARN] OCR backend installation failed. OCR features may not work.
    ) else (
        echo [OK] rapidocr-onnxruntime installed
    )
) else (
    echo [OK] winrt installed (Windows native OCR)
)

echo.
echo ========================================
echo  Setup complete!
echo ========================================
echo.
echo  Next steps:
echo    1. Run teach.bat       to calibrate
echo    2. Run run_checkin.bat to test
echo    3. Run install_task.bat (admin) to schedule
echo.
pause
