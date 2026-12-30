"""Everything the demo video shows, on this PC: python serve.py <folder with AriaNg's index.html>

- A fake web with invented files. aria2 reaches it as an HTTP proxy, so the links look real.
- Two aria2 of their own, without the hook (port 16801) and with it (port 16802).
- On http://127.0.0.1:16800: AriaNg, and /folder/, which lists what is really on disk.
"""
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from tests.test_hook import FILES, FakeFile, FakeMega, Server  # noqa: E402

PORT, PLAIN, HOOKED = 16800, 16801, 16802
MB = 1 << 20
ZIP, ISO = os.urandom(180 * MB), os.urandom(400 * MB)
FILES["Qw7nVx2K"] = FakeFile("field-recordings.7z", 90 * MB)
PAGE = b"<!DOCTYPE html>\n<html><title>telescope-data</title>" + b" " * 190_000 + b"</html>"
WEB = {  # address: (content, MB per second for each connection)
    "files.example.com/sky-survey.iso": (ISO, 1.6),
    "archive.org/details/telescope-data/telescope-data.zip": (PAGE, 50),
    "archive.org/download/telescope-data/telescope-data.zip": (ZIP, 5),
    "archive.org/metadata/telescope-data": (json.dumps({"metadata": {"mediatype": "data"}, "files": [
        {"name": "telescope-data.zip", "source": "original", "size": str(len(ZIP)),
         "sha1": hashlib.sha1(ZIP).hexdigest()}]}).encode(), 50),
}
ARIANG = Path(sys.argv[1]) / "index.html"


class DemoWeb(FakeMega):
    used_up = None  # when MEGA's quota ran out

    def over_quota(self):
        if FakeMega.sent < 45 * MB:
            return False
        DemoWeb.used_up = DemoWeb.used_up or time.time()
        return time.time() < DemoWeb.used_up + 4

    def do_GET(self):
        address = re.sub(r"^https?://", "", self.path)
        if address not in WEB:
            return super().do_GET()
        data, speed = WEB[address]
        asked = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
        first = int(asked[1]) if asked else 0
        last = int(asked[2]) if asked and asked[2] else len(data) - 1
        self.send_response(206 if asked else 200)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(last - first + 1))
        if asked:
            self.send_header("Content-Range", f"bytes {first}-{last}/{len(data)}")
        self.end_headers()
        block = 1 << 16
        for offset in range(first, last + 1, block):
            self.wfile.write(data[offset:min(offset + block, last + 1)])
            time.sleep(block / MB / speed)


def size(file):
    size = file.stat().st_size
    return f"{size / MB:,.0f} MB" if size > MB else f"{size / 1024:,.0f} KB"


class Window(FakeMega):
    """AriaNg and the folder, for the browser."""

    def do_GET(self):
        if self.path.startswith("/folder/"):
            folder = ROOT / self.path.split("/")[2]
            rows = "".join(f"<tr><td>{html.escape(f.name)}</td><td>{size(f)}</td></tr>"
                           for f in sorted(folder.iterdir()))
            body = FOLDER.replace("ROWS", rows).encode()
        else:
            body = ARIANG.read_bytes().replace(b"</head>", b"<style>body{zoom:1.5}</style></head>", 1)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


FOLDER = """<!DOCTYPE html><meta charset="utf-8"><title>Downloads</title><style>
body{font:26px "Segoe UI",sans-serif;margin:90px 150px;color:#222;background:#fff}h1{font-size:40px;font-weight:600}
table{border-collapse:collapse;width:1300px}td,th{padding:16px 14px;border-bottom:1px solid #ddd;text-align:left}
td:last-child,th:last-child{text-align:right}</style><h1>Downloads</h1>
<table><tr><th>Name</th><th>Size</th></tr>ROWS</table>"""


def start_aria2(name, port, hook):
    (ROOT / name).mkdir()
    lines = [f"dir={(ROOT / name).as_posix()}", "split=16", "max-connection-per-server=16", "min-split-size=1M",
             "file-allocation=none", "max-tries=2", "enable-rpc=true", "rpc-allow-origin-all=true",
             f"rpc-listen-port={port}", f"http-proxy={BASE}", f"stop-with-process={os.getpid()}"]
    if hook:
        ext = "cmd" if os.name == "nt" else "sh"
        lines += [f"on-download-{event}={(REPO / f'on_{script}.{ext}').as_posix()}"
                  for event, script in (("complete", "complete"), ("error", "error"))]
    conf = ROOT / f"{name}.conf"
    conf.write_text("\n".join(lines), encoding="utf-8")
    env = dict(os.environ, ARIA2_CONF=str(conf), LINKHOOK_STATE=str(ROOT / "state"), LINKHOOK_MEGA_API=f"{BASE}/cs",
               LINKHOOK_QUOTA_MARGIN="5", LINKHOOK_POLL="0.3", LINKHOOK_RETRY_WAIT="0.3", LINKHOOK_SCHEME="http",
               http_proxy=BASE, no_proxy="127.0.0.1", PYTHONDONTWRITEBYTECODE="1")
    subprocess.Popen(["aria2c", f"--conf-path={conf}"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
    ROOT = Path(temp)
    web = Server(("127.0.0.1", 0), DemoWeb)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    BASE = f"http://127.0.0.1:{web.server_port}"
    start_aria2("without", PLAIN, hook=False)
    start_aria2("with", HOOKED, hook=True)
    link = f"http://mega.nz/file/Qw7nVx2K#{FILES['Qw7nVx2K'].key}"
    Path(__file__).with_name("mega_link.txt").write_text(link, encoding="utf-8")
    print("ready", flush=True)
    Server(("127.0.0.1", PORT), Window).serve_forever()
