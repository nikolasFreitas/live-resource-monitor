@echo off
rem Starts the monitor from any folder. Options are passed through, for example: monitor.cmd --demo
setlocal DisableDelayedExpansion
set "NoDefaultCurrentDirectoryInExePath=1"
set "LRM_PATH=%~dp0"
if defined PYTHONPATH set "LRM_PATH=%~dp0;%PYTHONPATH%"
set "PYTHONPATH=%LRM_PATH%"
set "LRM_PY=python"
where /q $PATH:py && set "LRM_PY=py -3"
%LRM_PY% -P -m live_resource_monitor %*
exit /b %errorlevel%
