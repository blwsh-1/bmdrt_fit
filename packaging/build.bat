@echo off
rem ---------------------------------------------------------------
rem LEGACY (Plan A): PyInstaller onedir. BLOCKED by jax DLL init
rem failure in _MEIPASS; use build_sidecar.bat for the supported
rem package. Kept for reference / non-jax smoke builds only.
rem ---------------------------------------------------------------
rem Build bmdrt_fit (onedir) + portable zip.
rem   packaging\build.bat            build + zip
rem   packaging\build.bat installer  build + zip + Inno Setup
rem
rem Prereq (once, from repo root, Python 3.10):
rem   py -3.10 -m venv .buildenv
rem   .buildenv\Scripts\pip install -r requirements.txt
rem   .buildenv\Scripts\pip install pyinstaller
rem
rem ASCII only: cmd.exe reads .bat as GBK, Chinese comments break parsing.
rem ---------------------------------------------------------------
setlocal
set "ROOT=%~dp0.."
set "PY=%ROOT%\.buildenv\Scripts\python.exe"
set "DIST=%ROOT%\dist\bmdrt_fit"

if not exist "%PY%" (
  echo [build] Missing build venv: %PY%
  echo [build] py -3.10 -m venv .buildenv
  echo [build] .buildenv\Scripts\pip install -r requirements.txt pyinstaller
  exit /b 1
)

echo [build] interpreter:
"%PY%" -V

rem Dirty tree = artifact not reproducible; warn but do not block.
for /f %%G in ('git -C "%ROOT%" status --porcelain 2^>nul ^| find /c /v ""') do set "DIRTY=%%G"
if not "%DIRTY%"=="0" echo [build] WARNING: %DIRTY% modified file(s) - artifact will not match any commit.

echo [build] cleaning
if exist "%DIST%" rmdir /s /q "%DIST%"
if exist "%ROOT%\build\bmdrt_fit" rmdir /s /q "%ROOT%\build\bmdrt_fit"

echo [build] pyinstaller
"%PY%" -m PyInstaller --noconfirm --clean "%ROOT%\packaging\bmdrt_fit.spec"
if errorlevel 1 goto fail

rem Portable marker: data\ sits next to the exe instead of %LOCALAPPDATA%.
echo portable> "%DIST%\portable.flag"

if exist "%ROOT%\README.md" copy /y "%ROOT%\README.md" "%DIST%\README.md" >nul
if exist "%ROOT%\packaging\THIRD_PARTY_NOTICES.txt" copy /y "%ROOT%\packaging\THIRD_PARTY_NOTICES.txt" "%DIST%\" >nul

echo [build] zip
powershell -NoProfile -Command "Compress-Archive -Path '%DIST%' -DestinationPath '%ROOT%\dist\bmdrt_fit_portable.zip' -Force"
if errorlevel 1 goto fail

if /i "%~1"=="installer" (
  set "ISCC="
  if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
  if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
  if not defined ISCC (
    echo [build] ISCC.exe not found. Install Inno Setup 6 first.
    exit /b 1
  )
  echo [build] inno setup
  "%ISCC%" "%ROOT%\packaging\installer.iss"
  if errorlevel 1 goto fail
)

echo.
echo [build] OK
echo   portable : %ROOT%\dist\bmdrt_fit_portable.zip
if /i "%~1"=="installer" echo   installer: %ROOT%\dist\bmdrt_fit_setup.exe
exit /b 0

:fail
echo [build] FAILED (see output above)
exit /b 1
