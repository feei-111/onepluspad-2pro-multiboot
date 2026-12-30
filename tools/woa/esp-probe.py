#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Stage or remove a private, temporary PE boot tree over authorized adb root, never replace existing entries."""
import hashlib, subprocess, shlex, sys, tarfile
from pathlib import Path
serial, action, source = sys.argv[1:4]
if action not in ('put','remove','check','verify'): raise ValueError(action)
source=Path(source)
adb=['adb','-s',serial]
def call(cmd,stdin=None):
    result=subprocess.run(adb+['exec-out',"su -c "+shlex.quote('set -e\n'+cmd+'\nprintf "\\nERHAI_OK\\n"')],stdin=stdin,stdout=subprocess.PIPE)
    out=result.stdout.decode(errors='replace').replace('\r','')
    if result.returncode or not out.endswith('\nERHAI_OK\n'):
        raise RuntimeError(out[-500:])
    return out.removesuffix('\nERHAI_OK\n').strip()
def checksum(f):
    with f.open('rb') as fp: return hashlib.file_digest(fp,'sha256').hexdigest()
root='/mnt/erhai-pe-check'
paths=['sources','boot','EFI/microsoft','EFI/boot']
allowed=set(paths)
files=sorted((x for x in source.rglob('*') if x.is_file()),key=lambda x: (x.name in ('bootmgfw.efi','bootaa64.efi'),-x.stat().st_size))
if not files or not (source/'sources/boot.wim').is_file(): raise RuntimeError('missing local PE')
for f in files:
    r=f.relative_to(source)
    if not any(r.is_relative_to(p) for p in allowed) or f.is_symlink():raise ValueError(r)
print(call('''test "$(getprop ro.product.model)" = OPD2413
test "$(id -u)" = 0
test "$(readlink -f /dev/block/by-name/macos_esp)" = /dev/block/sda16
test "$(cat /sys/block/sda/sda16/start)" = 448380928
test "$(cat /sys/block/sda/sda16/size)" = 2097152
test "$(cat /sys/block/sda/queue/logical_block_size)" = 4096
! grep -q 'sda16 ' /proc/mounts || exit 1
grep 'slot_suffix' /proc/bootconfig
command -v sha256sum'''))
def inside(cmd,stdin=None):
    opt='ro' if action!='remove' else 'rw'
    return call('''test ! -e {root} || test -d {root}
mkdir -p {root}
mount -t vfat -o {opt},nodev,noexec,nosuid /dev/block/sda16 {root}
trap 'cd /; umount {root} && rmdir {root}' EXIT
cd {root}
test -s EFI/UniXNU/unixnu.toml
test -s EFI/DARWIN/BOOT.BIN
test -s EFI/erhai-installer/1.0.1-97a7d280/initramfs.img
'''.format(root=root,opt=opt)+cmd+'\ncd /\numount '+root+'\ntrap - EXIT\nrmdir '+root,stdin)
print(inside('df -k .; ls -a; ls EFI; sha256sum EFI/UniXNU/unixnu.toml EFI/DARWIN/VERSION'))
if action=='check': sys.exit()
# Use a non-TTY adb shell for the tar stream. FAT does not store POSIX owners.
items=[(f,shlex.quote(str(f.relative_to(source))),checksum(f)) for f in files]
dirs=sorted(set(str(p) for f,_,_ in items for p in f.relative_to(source).parents if str(p) not in ('.','EFI')),key=lambda x:(x.count('/'),x))
if action=='put':
    need=sum((f.stat().st_size+4095)//4096*4096 for f,_,_ in items)+4096*len(dirs)
    print(inside('\n'.join(['test ! -e '+p for p in paths])+f'\ntest "$(stat -f -c %a .)" -gt {need//4096}'))
    print('Temporary PE, bytes',need,flush=True)
    mountcmd="set -e\nmkdir -p "+root+"\nmount -t vfat -o rw,nodev,noexec,nosuid /dev/block/sda16 "+root+"\ntrap 'cd /; umount "+root+" && rmdir "+root+"' EXIT\ncd "+root+"\ntest -s EFI/DARWIN/BOOT.BIN\n"+'\n'.join(['test ! -e '+p for p in paths])+'\ntar -xf -\nsync'
    with subprocess.Popen(adb+['shell','-T',"su -c "+shlex.quote(mountcmd)],stdin=subprocess.PIPE) as proc:
        with tarfile.open(fileobj=proc.stdin,mode='w|',format=tarfile.USTAR_FORMAT) as tar:
            for f,p,_ in items:
                info=tar.gettarinfo(str(f),arcname=str(f.relative_to(source)))
                info.uid=info.gid=0
                info.uname=info.gname=''
                with f.open('rb') as data: tar.addfile(info,data)
        proc.stdin.close()
        if proc.wait():raise RuntimeError('adb transfer failed')
if action in ('put','verify'):
    print(inside('\n'.join('test "$(sha256sum '+p+' | cut -d " " -f 1)" = '+digest for f,p,digest in items)+'\ndf -k .'))
    print('Verified',len(items),'files')
else:
    # Windows Boot Manager updates the probe BCD and creates its transaction log.
    if len(sys.argv) == 5:
        import re
        for line in Path(sys.argv[4]).read_text().splitlines():
            hit=re.fullmatch(r'([a-f0-9]{64}) +EFI/microsoft/boot/(bcd|BCD[.]LOG)',line)
            if hit:
                name='EFI/microsoft/boot/'+hit[2]
                items=[v for v in items if v[1]!=name]+[(source/name,name,hit[1])]
    cmds=['if test -f '+p+'; then test "$(sha256sum '+p+' | cut -d " " -f 1)" = '+digest+'; fi' for _,p,digest in items]
    cmds+=['if test -f '+p+'; then rm -- '+p+'; fi' for _,p,digest in reversed(items)]
    cmds+=['if test -d '+shlex.quote(d)+'; then rmdir '+shlex.quote(d)+' || true; fi' for d in reversed(dirs)]
    print(inside('\n'.join(cmds)+'\nsync; df -k .; ls EFI; sha256sum EFI/UniXNU/unixnu.toml EFI/DARWIN/VERSION'))

