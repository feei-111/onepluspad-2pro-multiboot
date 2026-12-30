#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Exercise the same raw tty as installer-server with a pseudo terminal, including binary traffic."""
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tools/installer'), str(ROOT / 'tools/woa')]
import media_usb
import serve
from transport import Serial
import woa


class USB(unittest.TestCase):
    def test_serial(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'file'
            path.write_bytes(bytes(range(256)) * 34816)
            sock = Path(folder) / 'media.sock'
            master, slave = os.openpty()
            port = Serial(path=os.ttyname(slave))
            os.close(slave)
            errors = []

            def tablet():
                try:
                    with os.fdopen(master, 'rb') as reader, os.fdopen(os.dup(master), 'wb') as writer:
                        if reader.readline().rstrip() != media_usb.HELLO:
                            raise ValueError('HELLO')
                        media_usb.bridge(reader, writer, sock)
                except OSError as error:
                    if error.errno != 5:
                        errors.append(error)

            def host():
                try:
                    serve.send_usb(port, {'/file': (path, woa.describe(path)['chunks'][0])})
                except (OSError, ConnectionError):
                    pass
                except BaseException as error:
                    errors.append(error)

            threads = [threading.Thread(target=f, daemon=True) for f in (tablet, host)]
            for thread in threads:
                thread.start()
            try:
                for _ in range(100):
                    if sock.is_socket():
                        break
                    time.sleep(.02)
                client = media_usb.Opener(sock)
                url = 'http://localhost/file'
                with client.open(urllib.request.Request(url, method='HEAD'), 10) as data:
                    self.assertEqual(int(data.headers['Content-Length']), path.stat().st_size)
                    self.assertEqual(data.read(), b'')
                with self.assertRaises(FileNotFoundError):
                    client.open(url + 'x', 5)
                with client.open(url, 10) as data:
                    self.assertEqual(data.read(), path.read_bytes())
                with client.open(url, 10) as data:
                    self.assertEqual(data.read(2), b'\0\1')
                with client.open(url, 10) as data:
                    self.assertEqual(data.read(), path.read_bytes())
            finally:
                port.write(b'\n', time.monotonic()+3)
                for thread in threads:
                    thread.join(timeout=3)
                port.close()
            self.assertFalse(sock.exists())
            self.assertFalse(errors)
            self.assertTrue(all(not t.is_alive() for t in threads))


if __name__ == '__main__':
    unittest.main()
