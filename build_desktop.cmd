@echo off
setlocal
pushd "%~dp0"
if errorlevel 1 exit /b 1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0build_desktop.ps1" %*
set "DESKTOP_BUILD_EXIT_CODE=%errorlevel%"
popd
echo.
if not "%DESKTOP_BUILD_EXIT_CODE%"=="0" (
  echo Desktop build failed. See the error above.
) else (
  echo Desktop build completed. The output paths are shown above.
)
pause
exit /b %DESKTOP_BUILD_EXIT_CODE%
