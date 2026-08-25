@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion

rem ============================================================
rem  Build exe - packages script + dependencies into single exe
rem  No Python/pip/network needed on target machines
rem
rem  Usage: Right-click -> Run as administrator
rem  Prereq: Run setup.bat first to create .venv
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
set "SRC=%PROJECT_ROOT%\src"

rem Ensure pyinstaller is installed
"%PY%" -c "import PyInstaller" 2>nul || "%PY%" -m pip install pyinstaller

rem Ensure winrt is installed (Windows native OCR, zero model download)
"%PY%" -c "import winrt" 2>nul || "%PY%" -m pip install winrt

rem Clean previous build artifacts
if exist "%PROJECT_ROOT%\build" rmdir /s /q "%PROJECT_ROOT%\build" 2>nul

rem winrt hidden imports (lazy-loaded, PyInstaller may miss them)
set "WINRT_HIDDEN=--hidden-import winrt.windows.media.ocr --hidden-import winrt.windows.graphics.imaging --hidden-import winrt.windows.storage.streams --hidden-import winrt.windows.globalization --hidden-import winrt.windows.foundation"

rem Exclude rapidocr (avoid half-packed module crash)
set "EXCLUDE_RAPID=--exclude-module rapidocr_onnxruntime"

echo [1/2] Building checkin exe (no console)...
"%PY%" -m PyInstaller --noconfirm --onefile --windowed --name "WorkBuddy签到" --distpath "%DIST%" %WINRT_HIDDEN% %EXCLUDE_RAPID% "%SRC%\main.py"
if errorlevel 1 goto :fail

echo [2/2] Building calibration exe (with console)...
"%PY%" -m PyInstaller --noconfirm --onefile --console --name "WorkBuddy校准" --distpath "%DIST%" %WINRT_HIDDEN% %EXCLUDE_RAPID% "%SRC%\teach_launcher.py"
if errorlevel 1 goto :fail

echo.
echo Build complete! Exes in: %DIST%
echo   - WorkBuddy签到.exe  : Daily checkin (silent, no console)
echo   - WorkBuddy校准.exe  : Calibrate coordinates on new PC
echo.
echo Usage on other PC:
echo   1) Copy dist/ folder
echo   2) Run WorkBuddy校准.exe once to calibrate
echo   3) Run WorkBuddy签到.exe for daily auto checkin
goto :eof

:fail
echo Build failed, check errors above.
exit /b 1
