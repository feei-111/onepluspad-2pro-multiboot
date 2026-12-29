@echo off
setlocal
echo OPD2413 - Windows 11 ARM64 deployment
wpeinit
if errorlevel 1 goto fail
X:\Windows\System32\bind.exe
if errorlevel 1 goto fail
if not exist S:\EFI\Microsoft\Boot\BCD goto fail
if not exist S:\sources\boot.wim goto fail
echo Matched ESP, Windows and recovery volumes.
if not exist W:\ErhaiInstall.wim goto fail
if not exist W:\Erhai\Scratch mkdir W:\Erhai\Scratch
if exist W:\Erhai\applied.ok goto drivers
echo Applying Windows 11 ARM64 Pro, index 3...
dism /Apply-Image /ImageFile:W:\ErhaiInstall.wim /Index:3 /ApplyDir:W:\ /EA /Verify /ScratchDir:W:\Erhai\Scratch /LogPath:W:\Erhai\apply.log
if errorlevel 1 goto fail
echo applied>W:\Erhai\applied.ok
:drivers
if not exist W:\Windows\System32\winload.efi goto fail
if not exist W:\Windows\System32\Recovery\Winre.wim goto fail
if not exist W:\Windows\System32\reagentc.exe goto fail
echo Installing OPD2413 drivers...
dism /Image:W:\ /Add-Driver /Driver:X:\Erhai\Drivers /Recurse /ScratchDir:W:\Erhai\Scratch /LogPath:W:\Erhai\drivers.log
if errorlevel 1 goto fail
dism /Image:W:\ /Get-Drivers /Format:Table > W:\Erhai\drivers.txt
if errorlevel 1 goto fail
if not exist R:\Recovery\WindowsRE mkdir R:\Recovery\WindowsRE
xcopy W:\Windows\System32\Recovery\Winre.wim R:\Recovery\WindowsRE\ /h /y /v
if errorlevel 1 goto fail
W:\Windows\System32\reagentc.exe /setreimage /path R:\Recovery\WindowsRE /target W:\Windows
if errorlevel 1 goto fail
echo Installing Windows Boot Manager...
bcdboot W:\Windows /s S: /f UEFI /l zh-CN /c /v
if errorlevel 1 goto fail
bcdedit /store S:\EFI\Microsoft\Boot\BCD /enum {default} > W:\Erhai\bcd.txt
if errorlevel 1 goto fail
W:\Windows\System32\findstr.exe /i /l "winload.efi" W:\Erhai\bcd.txt >nul
if errorlevel 1 goto fail
W:\Windows\System32\findstr.exe /i /l "partition=W:" W:\Erhai\bcd.txt >nul
if errorlevel 1 goto fail
del /f /q W:\ErhaiInstall.wim W:\Erhai\applied.ok
del /f /q S:\EFI\erhai-installer\deploy.bin
del /f /q S:\sources\boot.wim S:\boot\boot.sdi
echo Windows Boot Manager installed. Choose Windows again until setup completes.
wpeutil reboot
exit /b
:fail
echo Deployment did not finish. Error %ERRORLEVEL%. Please photograph this screen.
exit /b 1
