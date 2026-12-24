@echo off
rem Listlark for Windows: double-click this file to start Listlark and open it in the browser.
rem
rem It looks for Python 3.11 or newer (LISTLARK_PYTHON, if set, is tried first: the full path of python.exe) and
rem says where to get it if there is none. The first time, it asks whether Listlark should start by itself from then
rem on. Your settings and data are not kept here but in your own data folder (python -m listlark paths says where).
setlocal
cd /d "%~dp0"
set "LISTLARK_PY="

if defined LISTLARK_PYTHON call :try "%LISTLARK_PYTHON%"
if not defined LISTLARK_PY call :try py -3
if not defined LISTLARK_PY call :try python
if not defined LISTLARK_PY call :try python3
if not defined LISTLARK_PY goto nopython

%LISTLARK_PY% -m listlark run --offer-autostart %*
if errorlevel 1 (
    echo.
    echo Listlark stopped with an error, see above.
    pause
)
endlocal
exit /b 0

rem Is this command a Python that can run Listlark? (The "python" that Windows offers before one is installed
rem only opens the Store: it fails here and is skipped.)
:try
%* -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 set "LISTLARK_PY=%*"
exit /b 0

:nopython
echo.
echo Listlark needs Python 3.11 or newer, and it was not found on this computer.
echo Download it from https://www.python.org/downloads/windows/ and install it.
echo In the installer, check "Add python.exe to PATH".
echo Then double-click Listlark.bat again.
echo.
pause
endlocal
exit /b 1
