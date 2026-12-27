"""End-to-end test: a real aria2 against a fake MEGA, with random files. No internet.

Run it from the repository's folder: python -m unittest -v
"""
import base64
import http.server
import json
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from sites import mega, safe_name  # noqa: E402


def aes(key, mode, data):
    return Cipher(algorithms.AES(key), mode).encryptor().update(data)


def xor(a, b):
    return bytes(x ^ y for x, y in zip(a, b))


def b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


class FakeFile:
    """A random file, encrypted the way MEGA does it."""

    def __init__(self, name, size):
        key, nonce = os.urandom(16), os.urandom(8)
        self.name, self.plain = name, os.urandom(size)
        self.encrypted = aes(key, modes.CTR(nonce + bytes(8)), self.plain)
        mac, offset, n = bytes(16), 0, 1
        while offset < size:
            chunk = self.plain[offset:offset + min(n, 8) * 131072]
            offset, n = offset + len(chunk), n + 1
            padded = chunk + bytes(-len(chunk) % 16)
            mac = aes(key, modes.ECB(), xor(mac, aes(key, modes.CBC(nonce * 2), padded)[-16:]))
        a, b, c, d = struct.unpack(">4I", mac)
        tail = nonce + struct.pack(">2I", a ^ b, c ^ d)
        attributes = b"MEGA" + json.dumps({"n": name}).encode()
        attributes += bytes(-len(attributes) % 16)
        self.key = b64(xor(key, tail) + tail)
        self.attributes = b64(aes(key, modes.CBC(bytes(16)), attributes))


FILES = {
    "AAAAAAAA": FakeFile("demo ñ 日本 & (v1) 100%.zip", 12_000_001),
    "EEEEEEEE": FakeFile("expired.zip", 3_000_000),
    "CCCCCCCC": FakeFile("damaged.zip", 400_000),
    "QQQQQQQQ": FakeFile("quota.zip", 60_000_000),
    "RRRRRRRR": FakeFile("deleted.zip", 400_000),
    "XXXXXXXX": FakeFile("broken.zip", 400_000),
    "TTTTTTTT": FakeFile("taken.zip", 400_000),
}
FILES["CCCCCCCC"].encrypted = bytes(16) + FILES["CCCCCCCC"].encrypted[16:]


class FakeMega(http.server.BaseHTTPRequestHandler):
    """MEGA's API, its web page and its storage. aria2 reaches it as an HTTP proxy."""
    protocol_version = "HTTP/1.1"
    expired, blocked, sent = set(), True, 0
    QUOTA = 20_000_000

    def log_message(self, *args):
        pass

    def reply(self, code, body):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        if code == 509:  # without this, the hook would wait an hour and the test would fail
            self.send_header("X-MEGA-Time-Left", "3")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        handle = json.loads(self.rfile.read(int(self.headers["Content-Length"])))[0]["p"]
        file = FILES.get(handle)
        url = f"http://127.0.0.1:{self.server.server_port}/dl/{handle}/{time.time_ns()}"
        self.reply(200, json.dumps([{"s": len(file.encrypted), "at": file.attributes, "g": url}
                                    if file else -9]).encode())

    def do_GET(self):
        cls, path = FakeMega, re.sub(r"^https?://[^/]+", "", self.path)
        if not path.startswith("/dl/"):
            return self.reply(200, b"hello" if path == "/normal.txt"
                              else b"<!DOCTYPE html>\n<html><title>MEGA</title></html>")
        handle = path.split("/")[2]
        if handle[0] == "R" or handle[0] == "Q" and self.over_quota():
            return self.reply(509, b"")
        if handle[0] == "X" or handle[0] == "E" and (not cls.expired or path in cls.expired):
            cls.expired.add(path)
            return self.reply(403, b"")
        data = FILES[handle].encrypted
        asked = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
        first = int(asked[1]) if asked else 0
        last = int(asked[2]) if asked and asked[2] else len(data) - 1
        self.send_response(206 if asked else 200)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(last - first + 1))
        if asked:
            self.send_header("Content-Range", f"bytes {first}-{last}/{len(data)}")
        self.end_headers()
        for offset in range(first, last + 1, 65536):
            if handle[0] == "Q":
                if self.over_quota():
                    self.close_connection = True
                    return
                cls.sent += 65536
                time.sleep(0.004)
            self.wfile.write(data[offset:min(offset + 65536, last + 1)])

    def over_quota(self):
        return FakeMega.blocked and FakeMega.sent >= self.QUOTA


class Server(http.server.ThreadingHTTPServer):
    def handle_error(self, *args):  # aria2 closing a connection is normal
        pass


def wait_until(check, seconds=30):
    end = time.time() + seconds
    while time.time() < end:
        result = check()
        if result:
            return result
        time.sleep(0.1)
    return None


class HookTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name)
        cls.out, cls.state = root / "out", root / "state"
        cls.out.mkdir()
        (cls.out / "taken.zip").write_text("mine")
        server = Server(("127.0.0.1", 0), FakeMega)
        cls.addClassCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            cls.port = free.getsockname()[1]
        end = "cmd" if os.name == "nt" else "sh"
        conf = root / "aria2.conf"
        conf.write_text("\n".join([
            f"dir={cls.out.as_posix()}", "continue=true", "split=16", "min-split-size=1M",
            "max-connection-per-server=16", "file-allocation=none", "max-tries=2",
            "max-concurrent-downloads=20", f"http-proxy={base}", "enable-rpc=true",
            f"rpc-listen-port={cls.port}", "rpc-secret=test",
            f"on-download-complete={(REPO / f'on_complete.{end}').as_posix()}",
            f"on-download-error={(REPO / f'on_error.{end}').as_posix()}"]), encoding="utf-8")
        env = dict(os.environ, ARIA2_CONF=str(conf), LINKHOOK_STATE=str(cls.state),
                   LINKHOOK_MEGA_API=f"{base}/cs", LINKHOOK_QUOTA_MARGIN="1",
                   LINKHOOK_RETRY_WAIT="0.3", PYTHONDONTWRITEBYTECODE="1", no_proxy="127.0.0.1")
        aria2 = subprocess.Popen(["aria2c", f"--conf-path={conf}"], env=env,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.addClassCleanup(aria2.wait, 10)
        cls.addClassCleanup(aria2.terminate)
        if not wait_until(cls.is_up, 10):
            raise RuntimeError("aria2 did not start")
        cls.scenario()

    @classmethod
    def rpc(cls, method, *params):
        body = json.dumps({"jsonrpc": "2.0", "id": "1", "method": f"aria2.{method}",
                           "params": ["token:test", *params]}).encode()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{cls.port}/jsonrpc", body, timeout=5) as response:
            return json.load(response)["result"]

    @classmethod
    def is_up(cls):
        try:
            return cls.rpc("getVersion")
        except OSError:
            return None

    @classmethod
    def paused(cls, name):
        return next((d for d in cls.rpc("tellWaiting", 0, 50)
                     if d["status"] == "paused" and name in d["files"][0]["path"]), None)

    @classmethod
    def scenario(cls):
        links = [f"http://mega.nz/file/{handle}#{file.key}" for handle, file in FILES.items()]
        links += [f"http://mega.nz/file/DDDDDDDD#{FILES['AAAAAAAA'].key}",
                  "http://mega.nz/file/KKKKKKKK", "http://example.com/normal.txt"]
        for link in links:
            cls.rpc("addUri", [link])
        cls.deleted = wait_until(lambda: cls.paused("deleted.zip"))
        if cls.deleted:
            cls.rpc("forceRemove", cls.deleted["gid"])
        cls.stopped = wait_until(lambda: cls.paused("quota.zip"))
        FakeMega.blocked, FakeMega.sent = False, 0  # the quota renews
        pending = cls.state / "pending"
        wait_until(lambda: (cls.out / "quota.zip").exists() and not any(pending.iterdir()))

    def note(self, label):
        return (self.out / f"Download error - {label}.txt").read_text("utf-8")

    def check(self, handle, name=None):
        file = FILES[handle]
        self.assertTrue((self.out / (name or file.name)).read_bytes() == file.plain)

    def test_downloads_and_decrypts(self):
        self.check("AAAAAAAA")

    def test_never_replaces_a_file(self):
        self.assertEqual((self.out / "taken.zip").read_text(), "mine")
        self.check("TTTTTTTT", "taken (1).zip")

    def test_expired_url_is_renewed(self):
        self.check("EEEEEEEE")

    def test_quota_pauses_then_resumes(self):
        self.assertTrue(self.stopped, "not shown as paused")
        self.assertRegex(Path(self.stopped["files"][0]["path"]).name,
                         r"^\[quota used up, next try \d\d\.\d\d\] quota\.zip\.")
        self.assertEqual(list(self.out.glob("*quota.zip.*")), [], "partial files left behind")
        self.check("QQQQQQQQ")
        self.assertLess(FakeMega.sent, 50_000_000, "started over instead of resuming")

    def test_deleted_while_waiting_stays_deleted(self):
        self.assertTrue(self.deleted, "not shown as paused")
        self.assertFalse((self.out / "deleted.zip").exists())
        self.assertEqual(list((self.state / "pending").iterdir()), [])

    def test_damaged_file_is_rejected(self):
        self.assertIn("integrity", self.note("damaged.zip"))
        self.assertFalse((self.out / "damaged.zip").exists())

    def test_errors_leave_a_note(self):
        self.assertIn("failed 4 times", self.note("broken.zip"))
        self.assertIn("not found", self.note("DDDDDDDD"))
        self.assertIn("complete file link", self.note("KKKKKKKK"))

    def test_other_downloads_are_left_alone(self):
        self.assertEqual((self.out / "normal.txt").read_text(), "hello")


class LinkTest(unittest.TestCase):
    def test_both_link_formats(self):
        key = "k" * 43
        expected = {"handle": "AAAAAAAA", "key": key}
        self.assertEqual(mega.parse(f"https://mega.nz/file/AAAAAAAA#{key}"), expected)
        self.assertEqual(mega.parse(f"https://mega.nz/#!AAAAAAAA!{key}"), expected)

    def test_other_hosts_are_not_mega(self):
        self.assertFalse(mega.owns("https://example.com/mega.nz/file/AAAAAAAA"))
        self.assertFalse(mega.owns("https://mega.nz.example.com/file/AAAAAAAA"))

    def test_names_cannot_leave_the_folder(self):
        self.assertEqual(safe_name("..\\../a:b.zip"), ".._.._a_b.zip")
        self.assertEqual(safe_name("NUL.txt"), "_NUL.txt")
        self.assertEqual(safe_name(".."), "_")


if __name__ == "__main__":
    unittest.main()
