@echo off
setlocal
"%~dp0runtime\python.exe" -E -s -B -X utf8 "%~dp0app\waveview.py" %*
exit /b %errorlevel%
