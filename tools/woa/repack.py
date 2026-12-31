#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Publish a media-free installer or bind a release to the user's own Windows installation files."""
import argparse
import hashlib
import json
import lzma
from pathlib import Path
import shutil
import struct
import tempfile

from package import BUILDER, HOOK, PREBUILT, REPO, need, woa


def repack(source, output, private):
    version = (REPO / 'VERSION').read_text().strip()
    image = source / 'installer.img'
    sums = {line.split()[1]: line.split()[0] for line in (source / 'PREBUILT-SHA256SUMS').read_text().splitlines()
            if line.strip()}
    names = ['installer.img', *PREBUILT['ARCHIVE_NAMES'].values(), 'prebuilt-manifest.json']
    for name in names:
        need(sums.get(name) == woa.sha(source / name), 'Release checksum mismatch: ' + name)
    original = image.read_bytes()
    boot = HOOK['read_v2_boot'](original)
    kernel = original[4096:4096 + struct.unpack_from('<I', original, 8)[0]]
    old = hashlib.sha256(boot['ramdisk']).hexdigest().encode()
    need(old in boot['cmdline'], 'Wrong installer ramdisk digest')
    need(not output.exists(), 'Choose a new output directory')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        tmp = Path(tmp)
        root = tmp / 'root'
        root.mkdir()
        # This is the project's own newc initramfs. Keep the kernel, DTB, executables and boot firmware.
        import subprocess
        subprocess.run(['cpio', '--quiet', '-idm', '--no-absolute-filenames'], cwd=root,
                       input=lzma.decompress(boot['ramdisk']), check=True)
        record = root / 'opt/erhai/multiboot/release.json'
        manifest = json.loads(record.read_text())
        need(manifest['channel'] == woa.CHANNEL and manifest['version'] == version, 'Wrong multiboot release')
        # Binding published assets must use the same boot composition as a build from source.
        multi = record.parent
        for layout in woa.WINDOWS_LAYOUTS:
            woa.boot_inputs(layout, multi)
        shutil.copyfile(woa.HOOK, root / 'opt/erhai/src/tools/boot-hook.py')
        for field in ('base', 'edition', 'media', 'wim_sha256'):
            manifest.pop(field, None)
        if private:
            media = private / 'media'
            names_to_bind = [woa.WINDOWS_IMAGE]
            if (media / woa.UBUNTU_IMAGE).is_file() or (media / woa.UBUNTU_BOOT).is_file():
                names_to_bind.extend((woa.UBUNTU_IMAGE, woa.UBUNTU_BOOT))
            names_to_bind.extend(p.relative_to(media).as_posix() for p in sorted((media / 'pe').rglob('*')) if p.is_file())
            need(woa.PE_REQUIRED.issubset(names_to_bind), 'Build the deployment PE first')
            manifest.update(edition='ARM64-Pro-3', base='http://127.0.0.1:18213',
                            wim_sha256=woa.sha(private / 'windows/sources/install.wim'),
                            media={name: woa.describe(media / name) for name in names_to_bind})
        record.write_text(json.dumps(manifest, sort_keys=True))
        archive = tmp / 'initramfs.cpio'
        BUILDER['newc'](root, archive)
        ramdisk = lzma.compress(archive.read_bytes(), format=lzma.FORMAT_XZ, check=lzma.CHECK_CRC32, preset=6)
        cmdline = boot['cmdline'].replace(old, hashlib.sha256(ramdisk).hexdigest().encode())
        payload = HOOK['write_v2_boot'](kernel, ramdisk, boot['dtb'], cmdline, boot['version'], boot['addresses'])
        dist = tmp / 'dist'
        dist.mkdir()
        HOOK['seal_boot_image'](payload, len(original), None, REPO / 'tools/build-support/avbtool.py', dist / 'installer.img')
        for name in names[1:]:
            shutil.copyfile(source / name, dist / name)
        if private:
            shutil.copyfile(record, dist / 'release.json')
        sums['installer.img'] = woa.sha(dist / 'installer.img')
        (dist / 'PREBUILT-SHA256SUMS').write_text(''.join(f'{sums[name]}  {name}\n' for name in names))
        dist.rename(output)
        print(output, sums['installer.img'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='Directory with the seven release files')
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--public', type=Path, metavar='OUT', help='Strip private media information and write seven assets')
    group.add_argument('--bind', type=Path, metavar='PRIVATE', help='Bind local media and write PRIVATE/release for USB')
    args = parser.parse_args()
    repack(args.source.resolve(), (args.public or args.bind / 'release').resolve(), args.bind)
