#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build an ARM64 PE USB file tree. No DOS setup or Windows deployment scripts."""
import hivex
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)

def node(h, name):
    n = h.root()
    for part in name.split('/'):
        n = h.node_get_child(n, part)
        if not n:
            raise ValueError('Missing SYSTEM key ' + name)
    return n

def prepare_hive(root):
    source = root / 'SYSTEM'
    keys = [('partmgr/Parameters', 'SanPolicy', 3), ('mountmgr', 'NoAutoMount', 1)]
    for write in (True, False):
        h = hivex.Hivex(str(source if write else root / 'SYSTEM.new'), write=write)
        for service, name, value in keys:
            n = node(h, 'ControlSet001/Services/' + service)
            raw = struct.pack('<I', value)
            if write:
                h.node_set_value(n, dict(key=name, t=4, value=raw))
            if h.value_value(h.node_get_value(n, name)) != (4, raw):
                raise ValueError(name + ' not applied')
        if write:
            h.commit(str(root / 'SYSTEM.new'))
        del h

def build(media, probe, out):
    source = media / 'sources/boot.wim'
    data = run('wimlib-imagex', 'info', source, '1', stdout=subprocess.PIPE).stdout
    if b'Windows PE (arm64)' not in data:
        raise ValueError('Expected ARM64 Windows PE at index 1')
    out.mkdir(parents=True)
    for tree in ('boot', 'efi'):
        shutil.copytree(media / tree, out / tree)
    shutil.copyfile(media / 'bootmgr.efi', out / 'bootmgr.efi')
    (out / 'sources').mkdir()
    wim = out / 'sources/boot.wim'
    run('wimlib-imagex', 'export', source, '1', wim, '--boot', '--threads=4')
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        shutil.copyfile(probe, root / 'probe.exe')
        run('wimlib-imagex', 'extract', wim.resolve(), '1', 'Windows/System32/config/SYSTEM', cwd=root)
        prepare_hive(root)
        (root / 'startnet.cmd').write_bytes(
            b'@echo off\r\nwpeinit\r\n:scan\r\ncls\r\n%SystemRoot%\\System32\\probe.exe\r\n'
            b'echo Press any key to rescan. Power off when finished.\r\npause >nul\r\ngoto scan\r\n')
        (root / 'winpeshl.ini').write_bytes(b'[LaunchApps]\r\n%SYSTEMROOT%\\System32\\cmd.exe, /d /k %SYSTEMROOT%\\System32\\startnet.cmd\r\n')
        files = [('SYSTEM.new', 'config/SYSTEM'), ('startnet.cmd', 'startnet.cmd'),
                 ('winpeshl.ini', 'winpeshl.ini'), ('probe.exe', 'probe.exe')]
        run('wimlib-imagex', 'update', wim.resolve(), '1', cwd=root, input=''.join(
            f'add {src} /Windows/System32/{dst}\n' for src, dst in files).encode())
        for src, dst in files:
            embedded = run('wimlib-imagex', 'extract', wim, '1', 'Windows/System32/'+dst,
                           '--to-stdout', stdout=subprocess.PIPE).stdout
            if embedded != (root / src).read_bytes():
                raise ValueError('Readback failed: '+src)
    run('wimlib-imagex', 'verify', wim)

if __name__ == '__main__':
    build(*map(Path, sys.argv[1:]))
