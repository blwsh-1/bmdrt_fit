@echo off
rem EIS batch panel (port 8766). Does not touch bmdrt bm_*.py files.
rem ASCII only on purpose: cmd.exe reads .bat as GBK on Chinese Windows.
setlocal
rem Stop stale panel server(s) on 8766 so the refreshed code is actually loaded.
for /f "tokens=5" %%P in ('netstat -ano ^| findstr /C:"127.0.0.1:8766" ^| findstr LISTENING') do taskkill /PID %%P /F >nul 2>&1
set "PY=D:\dmdrt\env\Scripts\python.exe"
if not exist "%PY%" set "PY=D:\autoeis_env\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
cd /d "%~dp0"
title EIS Panel - LS / Bayes, V / NA, auto sign, auto L
echo Starting EIS panel server...
echo Engine: LS / Bayes NUTS / bmdrt full auto (K, W, L)
echo Import: auto Im-sign detection; plots: Nyquist/Bode/DRT/Tafel/Rpol
rem A tiny hidden waiter opens the browser only after port 8766 accepts TCP.
rem The server itself stays in this window, so closing the window stops it.
start "" /MIN powershell -NoProfile -Command "$i=0; while($i -lt 100){try{$c=New-Object Net.Sockets.TcpClient -ArgumentList '127.0.0.1',8766; $c.Close(); Start-Process 'http://127.0.0.1:8766'; break}catch{Start-Sleep -Milliseconds 300; $i++}}"
"%PY%" server.py
pause
