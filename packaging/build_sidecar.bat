@echo off
rem Build the supported (sidecar) package. Plan A frozen build is blocked by jax DLLs.
rem Output: dist\bmdrt_fit_sidecar\ + dist\bmdrt_fit_sidecar.zip
setlocal
set "ROOT=%~dp0.."
set "PY=%ROOT%\.buildenv\Scripts\python.exe"
if not exist "%PY%" (
  echo [build] missing venv: %PY%
  echo [build] py -3.10 -m venv .buildenv
  exit /b 1
)
"%PY%" "%~dp0build_sidecar.py" --reuse-runtime --zip %*
if errorlevel 1 (
  echo [build] FAILED
  pause
  exit /b 1
)
echo.
echo [build] portable: %ROOT%\dist\bmdrt_fit_sidecar
echo [build] zip     : %ROOT%\dist\bmdrt_fit_sidecar.zip
pause
