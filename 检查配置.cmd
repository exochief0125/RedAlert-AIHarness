@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
set "TCL_LIBRARY=%CD%\Runtime\Python\tcl\tcl8.6"
set "TK_LIBRARY=%CD%\Runtime\Python\tcl\tk8.6"
"Runtime\Python\python.exe" -B -X utf8 Tools\prepare.py check
set "STATUS=%ERRORLEVEL%"
popd
if /i not "%~1"=="--quiet" pause
exit /b %STATUS%
