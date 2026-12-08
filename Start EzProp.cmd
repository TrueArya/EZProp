@echo off
setlocal
cd /d "%~dp0" || exit /b 1
call :find_python
if defined PY_EXE goto run
echo EZProp needs 64-bit Python 3.12. Windows Package Manager will download it
echo from its official source. Required tools, Python packages and the local
echo speech model may then be downloaded. It will not install optional tools.
choice /c YN /n /m "Continue? [Y/N] "
if errorlevel 2 exit /b 0
winget install --id Python.Python.3.12 --exact --version 3.12.10 --source winget --accept-source-agreements --accept-package-agreements
if errorlevel 1 goto failed
call :find_python
if not defined PY_EXE goto failed
set "APPROVAL=--approved-core"
:run
"%PY_EXE%" %PY_ARGS% "%~dp0src\startup_updater.py" %APPROVAL% %*
set "RESULT=%errorlevel%"
if not "%RESULT%"=="0" if /I not "%~1"=="--check" pause
exit /b %RESULT%
:failed
echo Python setup did not complete. See README.md for manual setup and retry.
pause
exit /b 1
:find_python
set "PY_EXE="
set "PY_ARGS="
for %%P in (".venv\Scripts\python.exe" "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" "%ProgramFiles%\Python312\python.exe") do (
    if exist "%%~P" (
        "%%~P" -I -c "import sys, struct; assert sys.version_info[:2] == (3, 12) and struct.calcsize('P') == 8" >nul 2>&1
        if not errorlevel 1 (
            set "PY_EXE=%%~P"
            exit /b 0
        )
    )
)
py -3.12-64 -I -c "import sys" >nul 2>&1
if not errorlevel 1 (
    set "PY_EXE=py"
    set "PY_ARGS=-3.12-64"
)
exit /b 0
