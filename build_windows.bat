@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

echo ============================================================================
echo  Roland TR-8S (.t8k) ^& TR-6S (.t6k) Sample ^& Kits Manager - Windows Builder
echo ============================================================================

REM Locate Python executable
set "PYTHON_EXE="
where python >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    set "PYTHON_EXE=python"
) else (
    for /d %%D in ("%LOCALAPPDATA%\Python\pythoncore-*") do (
        if exist "%%D\python.exe" set "PYTHON_EXE=%%D\python.exe"
    )
    if "!PYTHON_EXE!"=="" (
        for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python*") do (
            if exist "%%D\python.exe" set "PYTHON_EXE=%%D\python.exe"
        )
    )
)

if "!PYTHON_EXE!"=="" (
    echo [ERROR] Python was not found on this system.
    pause
    exit /b 1
)

echo [1/4] Checking build dependencies...
"!PYTHON_EXE!" -c "import numpy, scipy, PySide6, PyInstaller" >nul 2>nul
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Build dependencies are missing.
    echo        Install them with: "!PYTHON_EXE!" -m pip install ".[build]"
    pause
    exit /b 1
)

echo [2/4] Generating multi-resolution Windows .ico and .png icons...
"!PYTHON_EXE!" packaging\generate_icon.py
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Failed to generate icons.
    pause
    exit /b 1
)

echo [3/4] Building standalone Windows executable...
"!PYTHON_EXE!" -m PyInstaller --version >nul 2>nul
if %ERRORLEVEL% NEQ 0 (
    echo       Error: PyInstaller is required to build the standalone executable.
    echo       Install build dependencies with: "!PYTHON_EXE!" -m pip install ".[build]"
    exit /b 1
)
"!PYTHON_EXE!" -m PyInstaller --noconfirm packaging\tr_manager.spec
if %ERRORLEVEL% NEQ 0 (
    echo       Error: Standalone executable build failed.
    exit /b 1
)
"!PYTHON_EXE!" packaging\validate_package.py windows "dist\TR6S-TR8S-Sample-Kits-Manager-Windows-x64.exe"
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Windows package validation failed.
    exit /b 1
)

echo [4/4] Checking for Inno Setup (iscc.exe) installer compiler...
set "ISCC_EXE="
where iscc >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    set "ISCC_EXE=iscc"
) else if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" (
    set "ISCC_EXE=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
) else if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" (
    set "ISCC_EXE=%ProgramFiles%\Inno Setup 6\ISCC.exe"
)

if "!ISCC_EXE!"=="" (
    echo       Warning: Inno Setup 6 not found; standalone executable was built but installer will be skipped.
    echo.
    echo ============================================================================
    echo  Build Complete!
    echo  - Portable EXE:      %~dp0dist\TR6S-TR8S-Sample-Kits-Manager-Windows-x64.exe
    echo ============================================================================
    if "%1"=="" if not "%CI%"=="true" pause
    exit /b 0
)
echo       Compiling Windows Setup Wizard with Inno Setup...
"!ISCC_EXE!" packaging\installer.iss
if %ERRORLEVEL% NEQ 0 (
    echo       Error: Windows installer build failed.
    exit /b 1
)

echo.
echo ============================================================================
echo  Build Complete!
echo  - Portable EXE:      %~dp0dist\TR6S-TR8S-Sample-Kits-Manager-Windows-x64.exe
echo  - Setup Installer:   %~dp0dist\TR6S-TR8S-Sample-Kits-Manager-Setup-Windows-x64.exe
echo ============================================================================
if "%1"=="" if not "%CI%"=="true" pause
