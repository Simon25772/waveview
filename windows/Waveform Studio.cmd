@echo off
setlocal
start "" "%~dp0runtime\pythonw.exe" -E -s -B -X utf8 "%~dp0app\waveview.py" %*
