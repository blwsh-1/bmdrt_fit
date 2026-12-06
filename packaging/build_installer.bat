@echo off
rem Compile dist\bmdrt_fit_setup.exe with Inno Setup 6.
rem Prereq: packaging\build_sidecar.bat has produced dist\bmdrt_fit_sidecar\.
setlocal
set "ROOT=%~dp0.."
set "ISS=%~dp0installer.iss"
if not exist "%ROOT%\dist\bmdrt_fit_sidecar\runtime\pythonw.exe" (
  echo [installer] missing dist\bmdrt_fit_sidecar
  echo [installer] run packaging\build_sidecar.bat first
  exit /b 1
)
set "ISCC="
if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not defined ISCC (
  echo [installer] ISCC.exe not found. Install Inno Setup 6:
  echo   winget install --id JRSoftware.InnoSetup -e
  exit /b 1
)
"%ISCC%" "%ISS%"
if errorlevel 1 (
  echo [installer] FAILED
  pause
  exit /b 1
)
echo.
echo [installer] OK: %ROOT%\dist\bmdrt_fit_setup.exe
pause
