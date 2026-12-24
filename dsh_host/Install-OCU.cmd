@echo off
setlocal
set "PSModulePath=%SystemRoot%\System32\WindowsPowerShell\v1.0\Modules"
set "OCU_DSH_INSTALL_SCRIPT=%~dp0install-ocu.ps1"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -Command "$ErrorActionPreference='Stop'; try { & $env:OCU_DSH_INSTALL_SCRIPT; if ($null -eq $LASTEXITCODE) { exit 1 }; exit $LASTEXITCODE } catch [System.Management.Automation.PSSecurityException] { [Console]::Error.WriteLine('PowerShell policy blocked the trusted OCU script. No policy changed. Contact your administrator or install from the official ZIP manually.'); exit 3 } catch { [Console]::Error.WriteLine('OCU setup could not start.'); exit 1 }"
set "OCU_DSH_EXIT=%ERRORLEVEL%"
if "%OCU_DSH_EXIT%"=="3" pause
exit /b %OCU_DSH_EXIT%
