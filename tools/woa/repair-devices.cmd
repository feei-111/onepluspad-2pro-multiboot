@echo off
rem SPDX-License-Identifier: BSD-2-Clause-Patent
setlocal
rem Re-enumerate only known, unbound Erhai peripherals. Keep the installed INF packages.
powershell.exe -NoProfile -NonInteractive -Command ^
  "$ErrorActionPreference = 'Stop'; Get-PnpDevice -PresentOnly | Where-Object { $_.ConfigManagerErrorCode -eq 28 -and $_.InstanceId -match '^ACPI\\(HMRW7861|HMRS9177|HMRH8750)\\' } | ForEach-Object { pnputil.exe /remove-device $_.InstanceId; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE } }"
if not "%errorlevel%"=="0" exit /b 1
pnputil /scan-devices || exit /b 1
pnputil /enum-devices /connected /problem 10 | find /i "ACPI\HMRS0001\0" >nul
if not errorlevel 1 pnputil /restart-device "ACPI\HMRS0001\0"
pnputil /enum-devices /connected /problem
