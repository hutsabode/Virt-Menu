@echo off
rem Takes away what install.cmd put in.
net session >nul 2>&1
if errorlevel 1 (
  echo Right-click this file and choose "Run as administrator".
  pause
  exit /b 1
)
set "dir=%ProgramW6432%\Virt Menu Helper"
set "answer=%TEMP%\virtual-virtman-answer"
if not exist "%dir%\virtmenu-helper.exe" (
  echo The helper is not installed.
  pause
  exit /b 0
)
start /wait "" "%dir%\virtmenu-helper.exe" far off "%answer%"
type "%answer%"
rem A helper that stays, because it is a VM's own one, notices only at its start that this line is gone. Otherwise its folder goes, which the program can't delete while it runs.
findstr /c:"DONE removed" "%answer%" >nul
if errorlevel 1 (net stop VirtMenuHelper & net start VirtMenuHelper) else (rmdir /s /q "%dir%")
del "%answer%"
pause
