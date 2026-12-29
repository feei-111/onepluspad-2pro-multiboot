#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build the WinRE deployment image and its matching NTFS transport."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile
import sys

ROOT = Path(__file__).resolve().parent
DRIVERS = 'fc85b90c9026b5240cfd953a800f5dec606b0e31e0d0790a349d9447da41fcb4'


def run(*args, **kwargs):
    return subprocess.run(['wimlib-imagex', *args], check=True, **kwargs)


def build(media, drivers, binder, out):
    if hashlib.sha256(drivers.read_bytes()).hexdigest() != DRIVERS:
        raise ValueError('Expected OPD2413 v3 drivers 1226-1942')
    source = media / 'sources/install.wim'
    info = run('info', source, '3', stdout=subprocess.PIPE).stdout
    if b'Windows 11 Pro' not in info or b'ARM64' not in info:
        raise ValueError('Expected Windows 11 Pro ARM64 index 3')
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        run('extract', source, '3', 'Windows/System32/Recovery/Winre.wim', '--dest-dir=' + str(tmp),
            '--no-acls', '--no-attributes')
        wim = tmp / 'Winre.wim'
        if b'Windows Recovery Environment (arm64)' not in run('info', wim, '1', stdout=subprocess.PIPE).stdout:
            raise ValueError('Expected ARM64 Windows Recovery Environment')
        with zipfile.ZipFile(drivers) as z:
            z.extractall(tmp)
        drv = tmp / 'Erhai-WoA-Drivers-Standard/Drivers'
        if len(list(drv.rglob('*.inf'))) != 21:
            raise ValueError('Incomplete WoA driver package')
        shutil.copyfile(binder, tmp / 'bind.exe')
        (tmp / 'startnet.cmd').write_bytes((ROOT / 'finish.cmd').read_text().replace('\n', '\r\n').encode())
        (tmp / 'winpeshl.ini').write_bytes(b'[LaunchApps]\r\n%SYSTEMROOT%\\System32\\cmd.exe, /d /k %SYSTEMROOT%\\System32\\startnet.cmd\r\n')
        files = ('bind.exe', 'startnet.cmd', 'winpeshl.ini')
        changes = ''.join(f'add {src} /Windows/System32/{src}\n' for src in files)
        run('update', wim, '1', cwd=tmp, input=changes.encode())
        # Keep the unmodified recovery files and the deployment environment within the ESP budget.
        run('optimize', wim, '--recompress', '--compress=LZX:100', '--threads=4')
        run('verify', wim)
        for name in files:
            data = run('extract', wim, '1', 'Windows/System32/' + name, '--to-stdout', stdout=subprocess.PIPE).stdout
            if data != (tmp / name).read_bytes():
                raise ValueError('Wrong PE component ' + name)
        for name in ('Dism.exe', 'xcopy.exe', 'bcdboot.exe', 'bcdedit.exe', 'wpeutil.exe', 'reg.exe', 'find.exe'):
            run('dir', wim, '1', '--path=/Windows/System32/'+name, stdout=subprocess.DEVNULL)
        for name in ('efi/boot/bootaa64.efi', 'boot/boot.sdi'):
            target = out / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(media / name, target)
        ms = out / 'efi/microsoft/boot'
        shutil.copytree(media / 'efi/microsoft/boot', ms, dirs_exist_ok=True)
        shutil.copyfile(out / 'efi/boot/bootaa64.efi', ms / 'bootmgfw.efi')
        (out / 'sources').mkdir(exist_ok=True)
        shutil.copyfile(wim, out / 'sources/boot.wim')
        # The drivers travel with install.wim, outside the space-constrained ESP.
        subprocess.run(['bash', ROOT / 'pack-windows', source, out.parent, drv], check=True)


if __name__ == '__main__':
    build(*(Path(x).resolve() for x in sys.argv[1:]))
