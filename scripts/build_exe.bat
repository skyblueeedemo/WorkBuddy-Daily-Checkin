@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion

rem ============================================================
rem  Build exe - packages script + dependencies into single exe
rem  No Python/pip/network needed on target machines
rem
rem  Usage: Right-click -> Run as administrator
rem  Prereq: Run setup.bat first to create .venv
rem
rem  OCR backend: 当前 .venv 为 Python 3.13，winrt（Windows 原生 OCR）
rem  不可用，故采用 RapidOCR（模型随包自带、离线可用）。打包细节
rem  （hiddenimport + 模型 .onnx 收集）统一在 scripts/*.spec 中配置。
rem ============================================================

set "SCRIPT_DIR=%~dp0"
set "PROJECT_ROOT=%SCRIPT_DIR%.."
set "PY=%PROJECT_ROOT%\.venv\Scripts\python.exe"

if not exist "%PY%" (
    echo [ERROR] Virtual environment not found. Run setup.bat first.
    pause
    exit /b 1
)

set "DIST=%PROJECT_ROOT%\dist"
set "SPEC_DIR=%SCRIPT_DIR%"

rem Ensure pyinstaller is installed
"%PY%" -c "import PyInstaller" 2>nul || "%PY%" -m pip install pyinstaller

rem Optional: winrt (Windows native OCR) only for Python <= 3.11.
rem On 3.13 it is unavailable, so bundled RapidOCR is the active backend.
"%PY%" -c "import winrt" 2>nul && (
    echo [INFO] winrt available, native OCR enabled
) || (
    echo [INFO] winrt unavailable (needs Python ^<=3.11^); using bundled RapidOCR
)

rem Clean previous build artifacts
if exist "%PROJECT_ROOT%\build" rmdir /s /q "%PROJECT_ROOT%\build" 2>nul

echo [1/2] Building checkin exe (no console)...
"%PY%" -m PyInstaller --noconfirm --distpath "%DIST%" "%SPEC_DIR%WorkBuddy签到.spec"
if errorlevel 1 goto :fail

echo [2/2] Building calibration exe (with console)...
"%PY%" -m PyInstaller --noconfirm --distpath "%DIST%" "%SPEC_DIR%WorkBuddy校准.spec"
if errorlevel 1 goto :fail

echo.
echo Build complete! Exes in: %DIST%
echo   - WorkBuddy签到.exe  : Daily checkin (silent, no console)
echo   - WorkBuddy校准.exe  : Calibrate coordinates on new PC
echo.
goto :eof

:fail
echo Build failed, check errors above.
exit /b 1
