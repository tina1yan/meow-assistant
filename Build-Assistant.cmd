@echo off
setlocal
pushd "%~dp0"
call "%ProgramFiles(x86)%\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat" >nul
if errorlevel 1 exit /b 1
rc /nologo Assistant.rc
if errorlevel 1 exit /b 1
cl /nologo /O2 /EHsc /std:c++17 /utf-8 /MT /DWIN32_LEAN_AND_MEAN /DNOMINMAX /Fe:MeowAssistant.exe Launcher.cpp Assistant.res /link /SUBSYSTEM:WINDOWS shell32.lib user32.lib /opt:ref /opt:icf
set "ret=%ERRORLEVEL%"
popd
exit /b %ret%
