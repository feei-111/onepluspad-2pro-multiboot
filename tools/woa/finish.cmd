@echo off
rem SPDX-License-Identifier: BSD-2-Clause-Patent
setlocal EnableExtensions
echo OPD2413 - Windows 11 ARM64 deployment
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
if not exist W:\ErhaiInstall.wim goto fail
if not exist W:\Erhai\Drivers\01_qcom_smmu\qcom_smmu.inf goto fail
echo Matched ESP, Windows and recovery volumes.
if not exist W:\Erhai\Scratch mkdir W:\Erhai\Scratch
if exist W:\Erhai\applied.ok goto drivers
echo Applying Windows 11 ARM64 Pro, index 3...
dism /Apply-Image /ImageFile:W:\ErhaiInstall.wim /Index:3 /ApplyDir:W:\ /EA /Verify /ScratchDir:W:\Erhai\Scratch /LogPath:W:\Erhai\apply.log
if not "%errorlevel%"=="0" goto fail
echo applied>W:\Erhai\applied.ok
:drivers
if not exist W:\Windows\System32\winload.efi goto fail
if not exist W:\Windows\System32\Recovery\Winre.wim goto fail
if not exist W:\Windows\System32\reagentc.exe goto fail
echo Installing OPD2413 drivers...
set "args=/English /Image:%osroot%\ /ScratchDir:W:\Erhai\Scratch"
dism %args% /Add-Driver /Driver:W:\Erhai\Drivers /Recurse /LogPath:W:\Erhai\drivers.log
set "rc=%errorlevel%"
if not "%rc%"=="0" if not "%rc%"=="3010" goto fail
dism %args% /Get-Drivers /Format:Table /LogPath:W:\Erhai\list.log >W:\Erhai\drivers.txt
if not "%errorlevel%"=="0" goto fail
set /a seen=0
for /r W:\Erhai\Drivers %%F in (*.inf) do (
    find /i "%%~nxF" W:\Erhai\drivers.txt >nul || goto fail
    set /a seen+=1 >nul
)
echo Driver Store %seen% of 21
if not "%seen%"=="21" goto fail
if not exist R:\Recovery\WindowsRE mkdir R:\Recovery\WindowsRE
xcopy W:\Windows\System32\Recovery\Winre.wim R:\Recovery\WindowsRE\ /h /y /v
if not "%errorlevel%"=="0" goto fail
W:\Windows\System32\reagentc.exe /setreimage /path R:\Recovery\WindowsRE /target W:\Windows
if not "%errorlevel%"=="0" goto fail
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
del /f /q W:\ErhaiInstall.wim W:\Erhai\applied.ok
del /f /q S:\EFI\erhai-installer\deploy.bin
del /f /q S:\sources\boot.wim S:\boot\boot.sdi
echo Windows Boot Manager installed. Choose Windows again until setup completes.
wpeutil reboot
exit /b 0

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
