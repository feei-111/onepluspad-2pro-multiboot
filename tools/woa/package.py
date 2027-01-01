#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Repack a verified upstream installer with the local multiboot firmware and media catalog."""
import argparse
import hashlib
import json
import lzma
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.parse
import zipfile
import zlib

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'tools/installer'))
import woa
from layout import need

UPSTREAM_VERSION = '1.3.0'
UPSTREAM = '511a2a276ccf4a0142a4bf9da5c127ceeb195a2dfbbee9e680f6507dfb79b74f'
HOOK = runpy.run_path(str(REPO / 'tools/boot-hook.py'))
BUILDER = runpy.run_path(str(REPO / 'tools/installer-build'))
PREBUILT = runpy.run_path(str(REPO / 'tools/build-support/prebuilt.py'))


def catalog(media):
    names = [woa.WINDOWS_IMAGE, woa.UBUNTU_IMAGE, woa.UBUNTU_BOOT]
    names.extend(str(p.relative_to(media)) for p in sorted((media / 'pe').rglob('*')) if p.is_file())
    need(woa.PE_REQUIRED.issubset(names), 'Incomplete deployment PE')
    with (media / woa.WINDOWS_IMAGE).open('rb') as src:
        need(src.read(8) == b'WLPWM\0\0\0', 'Expected a pipable transport containing the original install.wim')
    return {name: woa.describe(media / name) for name in names}


def put(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_symlink():
        dst.unlink()
    shutil.copyfile(src, dst)
    dst.chmod(0o755 if os.access(src, os.X_OK) else 0o644)


def tools(work, root, tmp):
    packages = work / 'inputs/arm64'
    for line in (Path(__file__).parent / 'arm64.sha256').read_text().splitlines():
        digest, name = line.split()
        deb = packages / name
        need(woa.sha(deb) == digest, 'Wrong ARM64 package ' + name)
        archive = subprocess.check_output(['bsdtar', '-xOf', deb, 'data.tar.*'])
        subprocess.run(['bsdtar', '-xf', '-', '-C', tmp], input=archive, check=True)
    squash = work / 'private/squash-tools'
    for source, name in ((tmp / 'sbin/mkntfs', 'mkntfs'), (tmp / 'bin/ntfscat', 'ntfscat'), (tmp / 'usr/bin/wimlib-imagex', 'wimlib-imagex'),
                         (squash / 'usr/bin/unsquashfs', 'unsquashfs')):
        put(source, root / 'bin' / name)
    for tree in (tmp, squash):
        for source in tree.glob('usr/share/doc/*/copyright'):
            if source.is_file():
                put(source, root / source.relative_to(tree))
    for base, lib in ((tmp, 'lib/aarch64-linux-gnu/libntfs-3g.so.89'),
                      (tmp, 'lib/aarch64-linux-gnu/libfuse3.so.3'),
                      (tmp, 'usr/lib/aarch64-linux-gnu/libwim.so.15'),
                      (squash, 'usr/lib/aarch64-linux-gnu/liblz4.so.1'),
                      (squash, 'usr/lib/aarch64-linux-gnu/liblzo2.so.2')):
        dest = root / 'lib/aarch64-linux-gnu' / Path(lib).name
        if not dest.exists():
            put(base / lib, dest)
    qemu = work / 'inputs/usr/bin/qemu-aarch64-static'
    for name, flag in (('wimlib-imagex', '--version'), ('mkntfs', '--version'), ('ntfscat', '--version'), ('unsquashfs', '-help'),
                       ('busybox', '--list'), ('erhai-installer-ui', '--help')):
        result = subprocess.run([qemu, '-L', root, root / 'bin' / name, flag], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT)
        need(result.returncode == (2 if name == 'erhai-installer-ui' else 0) and result.stdout, f'{name} failed: {result.stdout[:300]!r}')
        if name == 'busybox':
            need(b'chroot' in result.stdout.split(), 'No chroot in BusyBox')
        print(name, result.stdout.splitlines()[0][:96])


def configure_release(root, version):
    # The original release supplied the kernel and filesystem. Its distribution URLs
    # must not survive repacking, including the self-image URL used after a reboot.
    assets = f"{PREBUILT['DEFAULT_RELEASE_BASE']}/v{version}"
    release = root / 'opt/erhai/release.json'
    info = json.loads(release.read_text())
    own = root / 'etc/erhai-installer.json'
    data = json.loads(own.read_text())
    src_version = root / 'opt/erhai/src/VERSION'
    need(info['version'] == data['version'] == src_version.read_text().strip() == UPSTREAM_VERSION,
         'Mismatched upstream installer version')
    src_version.write_text(version + '\n')
    info.update(version=version, assets=assets)
    data.update(version=version, url=assets + '/installer.img', channel=woa.CHANNEL)
    release.write_text(json.dumps(info) + '\n')
    own.write_text(json.dumps(data) + '\n')


def standalone(work, root, tmp, kernel, boot, version):
    """Tools for public installation. No Microsoft media or user-specific source is included."""
    target = root / 'opt/erhai/multiboot'
    bind = tmp / 'binder'
    subprocess.run([REPO / 'tools/woa/build-probe', bind, os.environ['MINGW_INCLUDE'], 'bind'], check=True)
    put(bind / 'bind.exe', target / 'bind.exe')
    release = json.loads((root / 'etc/erhai-installer.json').read_text())
    module = f'usr/lib/modules/{release["kernel_release"]}/kernel/fs/ntfs3/ntfs3.ko'
    # Kernel and matching GPL module from the same pinned OnePlus Ubuntu v1.0.2 release.
    data = subprocess.check_output(['unsquashfs', '-cat', work / 'private/media/ubuntu.squashfs', module])
    need(hashlib.sha256(data).hexdigest() == 'db822840ac56b2afb14e12662b6aefb83483fe9e0c51ec004870581f1c878fe9',
         'Wrong installer ntfs3 module')
    (root / 'lib/modules/ntfs3.ko').write_bytes(data)
    overlay = tmp / 'ubuntu'
    switch = tmp / 'boot-switch'
    subprocess.run([sys.executable, REPO / 'tools/boot-switch/build.py', '--host', switch,
                    REPO / 'boards/erhai/board.toml', '-static'], env=dict(os.environ, CC='aarch64-linux-gnu-gcc'), check=True)
    subprocess.run([REPO / 'tools/boot-switch/linux/install'], check=True,
                   env=dict(os.environ, DESTDIR=str(overlay), BOOT_SWITCH_BIN=str(switch)))
    (overlay / 'etc/fstab').write_text('/dev/disk/by-partlabel/linux_rootfs / ext4 defaults,noatime 0 1\n'
                                      '/dev/disk/by-partlabel/linux_data /home ext4 defaults,noatime 0 2\n')
    (overlay / 'etc/hostname').write_text('erhai\n')
    (overlay / 'etc/hosts').write_text('127.0.0.1 localhost\n127.0.1.1 erhai\n::1 localhost ip6-localhost ip6-loopback\n')
    subprocess.run(['tar', '--owner=0', '--group=0', '--mtime=@0', '--sort=name', '-C', overlay, '-cf',
                    target / 'ubuntu-tools.tar', 'etc', 'usr'], check=True)
    # retain_initrd keeps precisely the bytes measured by erhai-self-image, including the new installer itself.
    (target / 'Image').write_bytes(zlib.decompress(kernel, 31))
    (target / 'erhai.dtb').write_bytes(boot['dtb'])
    words = boot['cmdline'].decode().split()
    cmd = ' '.join(w for w in words if not w.startswith('erhai.initrd_sha256='))
    (target / 'cmdline').write_text(cmd + f' retain_initrd erhai.multiboot={woa.CHANNEL} erhai.release={version}')


def build(work, base, feed=None):
    version = (REPO / 'VERSION').read_text().strip()
    src = work / 'inputs' / ('v' + UPSTREAM_VERSION) / 'installer.img'
    need(woa.sha(src) == UPSTREAM, 'Wrong base installer')
    original = src.read_bytes()
    HOOK['parse_avb_footer'](original)
    boot = HOOK['read_v2_boot'](original)
    compressed = original[4096:4096 + struct.unpack_from('<I', original, 8)[0]]
    original_hash = hashlib.sha256(boot['ramdisk']).hexdigest().encode()
    need(original_hash in boot['cmdline'], 'Wrong upstream ramdisk digest')
    media = work / 'private/media'
    out = work / 'private/release' if base else work / 'dist' / ('v' + version)
    out.mkdir(parents=True, exist_ok=bool(base))
    with tempfile.TemporaryDirectory(dir=work / 'private') as name:
        tmp = Path(name)
        root = tmp / 'root'
        root.mkdir()
        subprocess.run(['cpio', '--quiet', '-idm', '--no-absolute-filenames'], input=lzma.decompress(boot['ramdisk']),
                       cwd=root, check=True)
        dest = root / 'opt/erhai'
        changed = ['bin/installer-device', 'bin/installer-server', 'opt/erhai/ui/erhai-installer-ui']
        for rel in ('tools/build-support/prebuilt.py', 'tools/installer/media_usb.py', 'tools/boot-hook.py', 'tools/installer/layout.py', 'tools/installer/main.py',
                    'tools/installer/tablet.py', 'tools/installer/setup_server.py', 'tools/installer/woa.py',
                    'tools/installer/windows_source.py', 'tools/installer/windows_deploy.py',
                    'tools/installer/windows-arm64.json', 'tools/woa/finish.cmd', 'tools/woa/repair-devices.cmd',
                    'tools/installer/isc_volumes.py', 'tools/build-support/tablet.py', 'boot/menu/config.py',
                    'boards/erhai/status-profile.json5', 'userland/update/erhai-update'):
            changed.append('opt/erhai/src/' + rel)
        additions = ['lib/modules/ntfs3.ko', 'bin/ntfscat', 'bin/wimlib-imagex', 'bin/mkntfs', 'bin/unsquashfs'] + [
            'lib/aarch64-linux-gnu/' + lib for lib in
            ('libntfs-3g.so.89', 'libfuse3.so.3', 'libwim.so.15', 'liblz4.so.1', 'liblzo2.so.2')]
        patch = {name: woa.sha(root / name) if (root / name).is_file() else None for name in changed}
        patch.update({name: None for name in additions if not (root / name).exists()})
        for name in changed[3:]:
            put(REPO / name.removeprefix('opt/erhai/src/'), root / name)
        put(REPO / 'boot/installer/server', root / 'bin/installer-server')
        put(REPO / 'boot/installer/device', root / 'bin/installer-device')
        put(work / 'ui/arm64/erhai-installer-ui', dest / 'ui/erhai-installer-ui')
        tools(work, root, tmp)
        for notice in ('NOTICE.md', 'LICENSES/Mu-UEFI-BSD-2-Clause-Patent.txt'):
            source = REPO / 'woa' / notice
            need(source.is_file(), 'Run git submodule update --init -- woa before packaging')
            put(source, root / 'usr/share/doc/erhai-woa' / notice)
        multi = dest / 'multiboot'
        zap = woa.ROLES['gpu_zap']
        with zipfile.ZipFile(work / 'inputs/Erhai-WoA-Drivers-Standard-1226-1942.zip') as drivers:
            (tmp / zap).write_bytes(drivers.read('Erhai-WoA-Drivers-Standard/Drivers/11_qcom_gpu/' + zap))
        files = {'stage0.bin': work / 'stage0/stage0.bin', zap: tmp / zap,
                 'woa.img': work / 'inputs/erhai-uefi-20261231.img'}
        for file in woa.ROLES.values():
            put(files.get(file, work / 'firmware' / file), multi / file)
        standalone(work, root, tmp, compressed, boot, version)
        (multi / 'overlay.json').write_text(json.dumps(patch, sort_keys=True))
        manifest = dict(channel=woa.CHANNEL, version=version, online=True, feed=feed or PREBUILT['RELEASES_API'],
                        sha256={p: woa.sha(multi / p) for p in woa.ROLES.values()})
        if base:
            manifest.update(base=base, edition='ARM64-Pro-3', media=catalog(media),
                            wim_sha256=woa.sha(work / 'private/windows/sources/install.wim'))
        (multi / 'release.json').write_text(json.dumps(manifest, sort_keys=True))
        for key in woa.WINDOWS_LAYOUTS:
            woa.boot_inputs(key, multi)
        configure_release(root, version)
        # The same archive hashes are used by the tablet, USB companion and release consumers.
        sums = (dest / 'prebuilt.sha256').read_text()
        assets = {line.split()[1]: line.split()[0] for line in sums.splitlines() if line.strip()}
        need(set(assets) == {*PREBUILT['ARCHIVE_NAMES'].values(), PREBUILT['MANIFEST_NAME']},
             'Incomplete release checksum list')
        for name, digest in assets.items():
            need(woa.sha(src.parent / name) == digest, 'Wrong release asset ' + name)
        # The four macOS archives keep their original component identities.
        name = PREBUILT['MANIFEST_NAME']
        prebuilt = json.loads((src.parent / name).read_text())
        need(prebuilt['version'] == UPSTREAM_VERSION, 'Mismatched base prebuilt manifest')
        prebuilt.update(version=version, upstream_version=UPSTREAM_VERSION)
        (tmp / name).write_text(json.dumps(prebuilt, indent=2, sort_keys=True) + '\n')
        assets[name] = woa.sha(tmp / name)
        sums = ''.join(f'{digest}  {file}\n' for file, digest in assets.items())
        (dest / 'prebuilt.sha256').write_text(sums)
        archive = tmp / 'installer.cpio'
        BUILDER['newc'](root, archive)
        ramdisk = lzma.compress(archive.read_bytes(), format=lzma.FORMAT_XZ, check=lzma.CHECK_CRC32, preset=6)
        cmdline = boot['cmdline'].replace(original_hash, hashlib.sha256(ramdisk).hexdigest().encode())
        cmdline += b' retain_initrd erhai.multiboot=' + woa.CHANNEL.encode() + b' erhai.release=' + version.encode()
        payload = HOOK['write_v2_boot'](compressed, ramdisk, boot['dtb'], cmdline, boot['version'], boot['addresses'])
        image = tmp / 'installer.img'
        HOOK['seal_boot_image'](payload, len(original), None, REPO / 'tools/build-support/avbtool.py', image)
        reread = image.read_bytes()
        HOOK['parse_avb_footer'](reread)
        parsed = HOOK['read_v2_boot'](reread)
        need(parsed == dict(boot, ramdisk=ramdisk, cmdline=cmdline), 'Repacked image differs')
        subprocess.run([sys.executable, REPO / 'boot/installer/erhai-self-image', tmp / 'check', '--from', image, '--any'],
                       check=True)
        print('payload', len(payload), 'capacity', len(original))
        for name in PREBUILT['ARCHIVE_NAMES'].values():
            put(src.parent / name, tmp / name)
        (tmp / PREBUILT['SUMS_NAME']).write_text(woa.sha(image) + '  installer.img\n' + sums)
        PREBUILT['verify_clean_prebuilt'](tmp)
        for name in (*assets, 'installer.img', PREBUILT['SUMS_NAME']):
            (tmp / name).replace(out / name)
        if base:
            put(multi / 'release.json', out / 'release.json')
        print((out / PREBUILT['SUMS_NAME']).read_text())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--public', action='store_true', help='Build the seven public assets without private media')
    mode.add_argument('--base', help='LAN URL for private media only, independent of the GitHub update feed')
    parser.add_argument('--feed', help='HTTPS release list of a compatible multiboot distribution')
    opts = parser.parse_args()
    need(opts.public or urllib.parse.urlparse(opts.base).scheme in ('http', 'https'), 'Expected media URL')
    need(not opts.feed or (opts.base and opts.feed.startswith('https://')), 'Custom HTTPS feed requires private media')
    build(opts.work.resolve(), opts.base.rstrip('/') if opts.base else None, opts.feed)
