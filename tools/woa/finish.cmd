@echo off
rem SPDX-License-Identifier: BSD-2-Clause-Patent
setlocal EnableExtensions
set "task=install"
echo OPD2413 - Windows 11 ARM64 %task%
wpeinit
if not "%errorlevel%"=="0" goto fail
X:\Windows\System32\bind.exe >X:\volumes.txt
if not "%errorlevel%"=="0" goto fail
set "winid="
for /f "tokens=1-4" %%A in (X:\volumes.txt) do (
    set "osroot=%%A"
    set "diskid=%%B"
    set "espid=%%C"
    set "winid=%%D"
)
if not defined winid goto fail
if not exist S:\EFI\Microsoft\Boot\BCD goto fail
if not exist S:\sources\boot.wim goto fail
if "%task%"=="drivers" (
    move /y S:\EFI\Microsoft\Boot\BCD.erhai S:\EFI\Microsoft\Boot\BCD || goto fail
)
if not exist W:\Erhai mkdir W:\Erhai
if not exist W:\Erhai\Scratch mkdir W:\Erhai\Scratch
set "drivers=W:\Erhai\Drivers"
if "%task%"=="repair" goto repair
if "%task%"=="drivers" (
    set "drivers=X:\ErhaiDrivers"
    goto drivers
)
if not exist W:\ErhaiInstall.wim goto fail
if not exist W:\Erhai\Drivers\01_qcom_smmu\qcom_smmu.inf goto fail
echo Matched ESP, Windows and recovery volumes.
if exist W:\Erhai\applied.ok goto drivers
echo Applying Windows 11 ARM64 Pro, index 3...
dism /Apply-Image /ImageFile:W:\ErhaiInstall.wim /Index:3 /ApplyDir:W:\ /EA /Verify /ScratchDir:W:\Erhai\Scratch /LogPath:W:\Erhai\apply.log
if not "%errorlevel%"=="0" goto fail
echo applied>W:\Erhai\applied.ok
:drivers
if not exist W:\Windows\System32\winload.efi goto fail
if "%task%"=="install" if not exist W:\Windows\System32\Recovery\Winre.wim goto fail
if not exist W:\Windows\System32\reagentc.exe goto fail
echo Installing OPD2413 drivers...
set "args=/English /Image:%osroot%\ /ScratchDir:W:\Erhai\Scratch"
dism %args% /Add-Driver /Driver:%drivers% /Recurse /LogPath:W:\Erhai\drivers.log
set "rc=%errorlevel%"
if not "%rc%"=="0" if not "%rc%"=="3010" goto fail
dism %args% /Get-Drivers /Format:Table /LogPath:W:\Erhai\list.log >W:\Erhai\drivers.txt
if not "%errorlevel%"=="0" goto fail
set /a seen=0
if not exist X:\Windows\System32\erhai-versions.txt goto fail
for /f "tokens=1,2" %%F in (X:\Windows\System32\erhai-versions.txt) do (
    call :verify_driver %%F %%G || goto fail
    set /a seen+=1 >nul
)
echo Driver store packages verified: %seen%
if "%seen%"=="0" goto fail
if "%task%"=="drivers" goto complete
if not "%seen%"=="21" goto fail
echo Disabling hibernation and Fast Startup in the new Windows installation...
reg load HKLM\ErhaiSystem W:\Windows\System32\config\SYSTEM || goto fail
call :disable_hibernation
set "rc=%errorlevel%"
reg unload HKLM\ErhaiSystem || goto fail
if not "%rc%"=="0" goto fail
set "dest=W:\Program Files\T200Pad"
if not exist "%dest%" mkdir "%dest%"
for %%F in (T200Pad.exe T200Power.exe) do (
    copy /y /v X:\Windows\System32\%%F "%dest%\%%F" >nul || goto fail
)
reg load HKLM\T200Software W:\Windows\System32\config\SOFTWARE || goto fail
call :install_t200
set "rc=%errorlevel%"
reg unload HKLM\T200Software || goto fail
if not "%rc%"=="0" goto fail
if not exist R:\Recovery\WindowsRE mkdir R:\Recovery\WindowsRE
xcopy W:\Windows\System32\Recovery\Winre.wim R:\Recovery\WindowsRE\ /h /y /v
if not "%errorlevel%"=="0" goto fail
W:\Windows\System32\reagentc.exe /setreimage /path R:\Recovery\WindowsRE /target W:\Windows
if not "%errorlevel%"=="0" goto fail
:repair
if not exist W:\Windows\System32\winload.efi goto fail
echo Installing Windows Boot Manager...
bcdboot W:\Windows /s S: /f UEFI /l zh-CN /c /v
if not "%errorlevel%"=="0" goto fail
set "bcd=S:\EFI\Microsoft\Boot\BCD"
reg load HKLM\ErhaiBCD "%bcd%" || goto fail
call :system_store
set "rc=%errorlevel%"
reg unload HKLM\ErhaiBCD || goto fail
if not "%rc%"=="0" (
    echo Windows system BCD validation or registration failed.
    goto fail
)
bcdedit /store "%bcd%" /enum {default} > W:\Erhai\bcd.txt
if not "%errorlevel%"=="0" goto fail
find /i "\Windows\system32\winload.efi" W:\Erhai\bcd.txt >nul || goto fail
if "%task%"=="install" del /f /q W:\ErhaiInstall.wim W:\Erhai\applied.ok
:complete
del /f /q S:\EFI\erhai-installer\deploy.bin
if exist S:\EFI\erhai-installer\windows.json del /f /q S:\EFI\erhai-installer\windows.json
del /f /q S:\sources\boot.wim S:\boot\boot.sdi
echo Windows %task% completed. Choose Windows again.
wpeutil reboot
exit /b 0

:disable_hibernation
rem powercfg would affect WinRE. Set HibernateEnabled in the control set Windows will boot.
set "cs="
for /f "tokens=3" %%C in ('reg query HKLM\ErhaiSystem\Select /v Default ^| find "REG_DWORD"') do set /a "cs=%%C" >nul
if not defined cs exit /b 1
if %cs% lss 1 exit /b 1
if %cs% gtr 999 exit /b 1
set "cs=00%cs%"
set "power=HKLM\ErhaiSystem\ControlSet%cs:~-3%\Control\Power"
reg query "%power%" >nul || exit /b 1
reg add "%power%" /v HibernateEnabled /t REG_DWORD /d 0 /f || exit /b 1
for /f "tokens=2,3" %%T in ('reg query "%power%" /v HibernateEnabled') do if "%%T %%U"=="REG_DWORD 0x0" exit /b 0
exit /b 1

:install_t200
echo Installing the T200 test certificate and enabling T200Pad at sign-in...
X:\Windows\System32\LocalPublisher.exe || exit /b 1
for %%S in (ROOT TrustedPublisher) do (
    reg query "HKLM\T200Software\Microsoft\SystemCertificates\%%S\Certificates\EBCB34D7C4754D318E82A47FE7CA992B21C50DBA" /v Blob >nul || exit /b 1
)
set "run=HKLM\T200Software\Microsoft\Windows\CurrentVersion\Run"
reg add "%run%" /v T200Pad /t REG_SZ /d "\"C:\Program Files\T200Pad\T200Pad.exe\"" /f || exit /b 1
reg query "%run%" /v T200Pad >nul || exit /b 1
exit /b 0

:verify_driver
rem Match the original INF and the complete version on the same DISM table row.
for /f "tokens=1-8 delims=|" %%a in ('find /i "%1" W:\Erhai\drivers.txt') do (
    for /f "tokens=1" %%n in ("%%b") do if /i "%%n"=="%1" (
        for /f "tokens=1" %%v in ("%%g") do if "%%v"=="%2" exit /b 0
    )
)
echo Missing driver %1 version %2
exit /b 1

:system_store
set "objects=HKLM\ErhaiBCD\Objects"
set "manager={9dea862c-5cdd-4e70-acc1-f32b344d4795}"
set "loader="
for /f "tokens=3" %%L in ('reg query %objects%\%manager%\Elements\23000003 /v Element ^| find "REG_SZ"') do set "loader=%%L"
if not defined loader exit /b 1
call :partition %manager% 11000001 %espid% || exit /b 1
call :partition %loader% 11000001 %winid% || exit /b 1
call :partition %loader% 21000001 %winid% || exit /b 1
reg add HKLM\ErhaiBCD\Description /v System /t REG_DWORD /d 1 /f || exit /b 1
reg add HKLM\ErhaiBCD\Description /v TreatAsSystem /t REG_DWORD /d 1 /f || exit /b 1
exit /b 0

:partition
rem A GPT device element contains the partition GUID followed by the disk GUID.
reg query %objects%\%1\Elements\%2 /v Element | find /i "%3" | find /i "%diskid%" >nul
exit /b %errorlevel%

:fail
echo Deployment did not finish. Please photograph this screen.
exit /b 1
