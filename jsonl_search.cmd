@echo off
setlocal
title jsonl_search
rem Double-click to start; drop a data file on this file to open it directly.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1" %*
exit /b %errorlevel%
