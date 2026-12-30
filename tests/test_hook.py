"""End-to-end test: a real aria2 against a fake MEGA, with random files. No internet.

Run it from the repository's folder: python -m unittest -v
"""
import base64
import http.server
import json
import os
import re
import signal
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
from unittest import mock

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import hook  # noqa: E402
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
    "QBBBBBBB": FakeFile("played.zip", 5_000_000),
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
                time.sleep(0.05 if handle[1] == "B" else 0.004)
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


class Aria2Test(unittest.TestCase):
    """A real aria2 of its own, with the hook set up as the README says."""

    web = FakeMega

    @classmethod
    def prepare(cls, quota_margin=1):
        FakeMega.blocked, FakeMega.sent = True, 0
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name)
        cls.out, cls.state = root / "out", root / "state"
        cls.out.mkdir()
        server = Server(("127.0.0.1", 0), cls.web)
        cls.addClassCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            cls.port = free.getsockname()[1]
        cls.conf, session = root / "aria2.conf", root / "aria2.session"
        session.touch()
        cls.conf.write_text("\n".join([
            f"dir={cls.out.as_posix()}", "split=16", "min-split-size=1M",
            "max-connection-per-server=16", "file-allocation=none", "max-tries=2",
            "max-concurrent-downloads=20", f"http-proxy={base}", "enable-rpc=true",
            f"rpc-listen-port={cls.port}", "rpc-secret=test",
            f"input-file={session.as_posix()}", f"save-session={session.as_posix()}",
            "save-session-interval=60",
            f"on-download-complete={cls.script('on_complete')}",
            f"on-download-error={cls.script('on_error')}"]), encoding="utf-8")
        cls.env = dict(os.environ, ARIA2_CONF=str(cls.conf), LINKHOOK_STATE=str(cls.state),
                       LINKHOOK_MEGA_API=f"{base}/cs", LINKHOOK_QUOTA_MARGIN=str(quota_margin),
                       LINKHOOK_RETRY_WAIT="0.3", LINKHOOK_POLL="0.3",
                       LINKHOOK_SCHEME="http", http_proxy=base,
                       PYTHONDONTWRITEBYTECODE="1", no_proxy="127.0.0.1")
        cls.start_aria2()

    @staticmethod
    def script(name):
        return (REPO / f"{name}.{'cmd' if os.name == 'nt' else 'sh'}").as_posix()

    @classmethod
    def start_aria2(cls):
        aria2 = subprocess.Popen(["aria2c", f"--conf-path={cls.conf}"], env=cls.env,
                                 start_new_session=True,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.addClassCleanup(aria2.wait, 10)
        cls.addClassCleanup(aria2.terminate)
        if not wait_until(cls.is_up, 10):
            raise RuntimeError("aria2 did not start")
        cls.aria2 = aria2

    @classmethod
    def crash(cls):
        """End aria2 and the hooks it started at once, like a PC that shuts down."""
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(cls.aria2.pid)],
                           stdout=subprocess.DEVNULL, check=True)
        else:
            os.killpg(cls.aria2.pid, signal.SIGKILL)
        cls.aria2.wait(10)

    @classmethod
    def add(cls, handle):
        cls.rpc("addUri", [f"http://mega.nz/file/{handle}#{FILES[handle].key}"])

    @classmethod
    def wait_for(cls, *names):
        """The name alone is not enough: the hook reserves it before the file is in place."""
        pending = cls.state / "pending"
        wait_until(lambda: all((cls.out / name).exists() for name in names)
                   and not any(pending.iterdir()))

    @classmethod
    def log(cls):
        return (cls.state / "hook.log").read_text("utf-8")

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

    def check(self, handle, name=None):
        file = FILES[handle]
        self.assertTrue((self.out / (name or file.name)).read_bytes() == file.plain)


class HookTest(Aria2Test):
    @classmethod
    def setUpClass(cls):
        cls.prepare()
        (cls.out / "taken.zip").write_text("mine")
        for handle in FILES:
            if handle != "QBBBBBBB":
                cls.add(handle)
        for link in (f"http://mega.nz/file/DDDDDDDD#{FILES['AAAAAAAA'].key}",
                     "http://mega.nz/file/KKKKKKKK", "http://example.com/normal.txt"):
            cls.rpc("addUri", [link])
        cls.deleted = wait_until(lambda: cls.paused("deleted.zip"))
        if cls.deleted:
            cls.rpc("forceRemove", cls.deleted["gid"])
        cls.stopped = wait_until(lambda: cls.paused("quota.zip"))
        FakeMega.blocked, FakeMega.sent = False, 0  # the quota renews
        cls.wait_for("quota.zip")

    def note(self, label):
        return (self.out / f"Download error - {label}.txt").read_text("utf-8")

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
        self.assertIn("not in the list anymore, stopped waiting deleted.zip", self.log())

    def test_damaged_file_is_rejected(self):
        self.assertIn("integrity", self.note("damaged.zip"))
        self.assertFalse((self.out / "damaged.zip").exists())

    def test_errors_leave_a_note(self):
        self.assertIn("failed 4 times", self.note("broken.zip"))
        self.assertIn("not found", self.note("DDDDDDDD"))
        self.assertIn("complete file link", self.note("KKKKKKKK"))

    def test_other_downloads_are_left_alone(self):
        self.assertEqual((self.out / "normal.txt").read_text(), "hello")


class RestartTest(Aria2Test):
    """The PC shuts down while two downloads wait for the quota."""

    @classmethod
    def setUpClass(cls):
        cls.prepare(quota_margin=7)
        for handle in ("QQQQQQQQ", "QBBBBBBB"):
            cls.add(handle)
            if not wait_until(lambda: cls.paused(FILES[handle].name)):
                raise RuntimeError("it did not stop for the quota")
        cls.crash()
        FakeMega.blocked, FakeMega.sent = False, 0  # the quota renews with the PC off
        cls.start_aria2()
        cls.listed = [cls.paused("quota.zip"), cls.paused("played.zip")]
        cls.watcher = subprocess.Popen([cls.script("on_start")], env=cls.env)
        cls.addClassCleanup(cls.watcher.wait, 30)
        time.sleep(1)
        cls.early = cls.paused("quota.zip")
        if cls.listed[1]:
            cls.rpc("unpause", cls.listed[1]["gid"])
        cls.wait_for("quota.zip", "played.zip")

    def test_the_list_survives(self):
        self.assertTrue(all(self.listed), "aria2 forgot them")

    def test_the_wait_goes_on_and_ends(self):
        self.assertTrue(self.early, "it did not wait for the time the site gave")
        self.check("QQQQQQQQ")
        self.assertLess(FakeMega.sent, 50_000_000, "started over instead of resuming")
        self.assertIn("trying again quota.zip", self.log())

    def test_play_ends_the_wait(self):
        self.check("QBBBBBBB")
        self.assertIn("resumed by hand, stopped waiting played.zip", self.log())
        self.assertNotIn("trying again played.zip", self.log())

    def test_nothing_is_left_behind(self):
        self.assertEqual(self.watcher.wait(10), 0)
        self.assertEqual(list((self.state / "pending").iterdir()), [])
        self.assertNotIn("Traceback", self.log())


class WaitTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        (self.state / "pending").mkdir()
        patch = mock.patch.multiple(hook, STATE=self.state, PENDING=self.state / "pending", POLL=0,
                                    rpc=mock.Mock(side_effect=ConnectionRefusedError("closed")))
        patch.start()
        self.addCleanup(patch.stop)
        hook.save_job("a" * 16, {"name": "a.zip", "until": 0})

    def test_aria2_closed_keeps_the_download_and_says_so(self):
        hook.watch()
        self.assertEqual(len(hook.waiting()), 1)
        self.assertIn("1 still waiting until it starts", (self.state / "hook.log").read_text("utf-8"))

    def test_a_paused_download_is_in_the_list_before_its_file(self):
        def rpc(method, *params):
            self.assertEqual(len(hook.waiting()), 1, "it would look deleted")
        with mock.patch.object(hook, "rpc", rpc):
            hook.queue({"dir": "", "out": "", "until": 1}, "http://x", pause=True)
        self.assertEqual(len(hook.waiting()), 2)

    def test_a_failed_swap_leaves_a_note(self):
        def rpc(method, *params):
            if method == "addUri":
                raise ConnectionResetError("no luck")
            return {"status": "removed" if self.gone else "paused"} if method == "tellStatus" \
                else setattr(self, "gone", True)
        self.gone = False
        hook.save_job("a" * 16, {"name": "a.zip", "until": 0, "dir": str(self.state), "out": "a.enc",
                                 "site": "mega", "link": {}})
        with mock.patch.object(hook, "rpc", rpc), \
                mock.patch.object(mega, "resolve", return_value={"url": "http://x"}):
            hook.watch()
        self.assertIn("no luck", (self.state / "Download error - a.zip.txt").read_text("utf-8"))
        self.assertEqual(list((self.state / "pending").iterdir()), [])

    def test_only_one_process_looks_after_them(self):
        with hook.lock():
            hook.watch()
        hook.rpc.assert_not_called()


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
