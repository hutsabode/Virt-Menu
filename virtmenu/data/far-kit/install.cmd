@echo off
rem Connects this computer to the virtual-virtman that made this folder, so that its programs can be shown here as windows. No MeshCentral is needed.
rem What the helper says at the end goes to the file answer-NAME in this folder. virtual-virtman must read it, because it lets nobody in whose certificate it doesn't know.
rem The file holds no secret: the helper's key stays on this computer.
net session >nul 2>&1
if errorlevel 1 (
  echo Right-click this file and choose "Run as administrator".
  pause
  exit /b 1
)
set "its=%~dp0"
set "answer=%~dp0answer-%COMPUTERNAME%"
start /wait "" "%its%virtmenu-helper.exe" far on "%its%settings" "%answer%"
if not exist "%answer%" (
  echo The helper did not start. A virus scanner may have stopped it.
  pause
  exit /b 1
)
>>"%answer%" echo SYSTEM Windows
>>"%answer%" echo NAME %COMPUTERNAME%
type "%answer%"
echo.
echo Take this folder back to virtual-virtman and press "Read the answer" there.
pause
