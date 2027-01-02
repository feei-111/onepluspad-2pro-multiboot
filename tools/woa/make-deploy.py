#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build the WinRE deployment image and its matching NTFS transport."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / 'installer'))
import windows_deploy
import windows_source


def run(*args, **kwargs):
    return subprocess.run(['wimlib-imagex', *args], check=True, **kwargs)


def build(media, drivers, binder, out):
    if hashlib.sha256(drivers.read_bytes()).hexdigest() != windows_source.STANDARD_SHA:
        raise ValueError('Expected ' + windows_source.STANDARD)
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
        drv = tmp / 'Drivers'
        versions = windows_source.extract_drivers(drivers, drv, 'install')
        windows_deploy.build_wim(tmp, wim, 'install', versions, binder)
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
