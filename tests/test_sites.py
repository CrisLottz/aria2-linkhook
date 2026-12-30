"""The open sites: a real aria2 against a fake web with their addresses. No internet."""
import hashlib
import json
import os
import re
import unittest

from sites import archive, dropbox, find, github, huggingface

from .test_hook import Aria2Test, FakeMega, wait_until

PAGE = b"\n" * 600 + b"<!DOCTYPE html>\n<html><title>A page</title>" + b"." * 300_000 + b"</html>"
DATA = os.urandom(3_000_000)
SMALL = b'{"invented": true}\n'


def sha1(data):
    return hashlib.sha1(data).hexdigest()


def item(*files, **about):
    return json.dumps({"files": [dict(source="original", **file) for file in files],
                       "metadata": {"mediatype": "data", **about}}).encode()


def hub(path, data, large):
    git = sha1(b"blob %d\0" % len(data) + data)
    return json.dumps([{"type": "file", "path": path, "size": len(data), "oid": git,
                        **({"lfs": {"oid": hashlib.sha256(data).hexdigest()}} if large else {})}]).encode()


META = {"name": "x_meta.xml", "format": "Metadata", "size": "9"}
IA, HF, API = "archive.org", "huggingface.co", "huggingface.co/api"
FILES = {  # address: what the site answers
    f"{IA}/metadata/one-file": item(META, {"name": "map ñ (1).tif", "size": str(len(DATA)), "sha1": sha1(DATA)}),
    f"{IA}/download/one-file/map%20%C3%B1%20%281%29.tif": DATA,
    f"{IA}/metadata/many-files": item(META, {"name": "a.txt"}, {"name": "disc 1/b.txt", "size": str(len(SMALL)),
                                                                "sha1": sha1(SMALL)}),
    f"{IA}/download/many-files/disc%201/b.txt": SMALL,
    f"{IA}/metadata/damaged": item({"name": "damaged.bin", "size": str(len(SMALL)), "sha1": sha1(b"other")}),
    f"{IA}/download/damaged/damaged.bin": SMALL,
    f"{IA}/metadata/nothing": b"{}",
    f"{IA}/metadata/library-book": item({"name": "book.pdf"}, **{"access-restricted-item": "true"}),
    f"{API}/models/acme/tiny/paths-info/main": hub("weights.bin", DATA, True),
    f"{HF}/acme/tiny/resolve/main/weights.bin": DATA,
    f"{API}/datasets/acme/birds/paths-info/main": hub("data/birds.json", SMALL, False),
    f"{HF}/datasets/acme/birds/resolve/main/data/birds.json": SMALL,
    f"{API}/models/acme/busy/paths-info/main": hub("busy.bin", SMALL, True),
    f"{HF}/acme/busy/resolve/main/busy.bin": SMALL,
    "www.dropbox.com/scl/fi/abc/photo.jpg?rlkey=k1&dl=1": DATA,
    "github.com/acme/tool/raw/main/docs/guide.html": b"<html>the real file</html>",
}
HEADERS = {"www.dropbox.com/scl/fi/abc/photo.jpg?rlkey=k1&dl=1":
           {"Content-Disposition": "attachment; filename=\"nino.jpg\"; filename*=UTF-8''ni%C3%B1o.jpg"}}
ERRORS = {f"{API}/models/acme/private/paths-info/main": 401}


class FakeWeb(FakeMega):
    busy = True

    def do_GET(self):
        address = re.sub(r"^https?://", "", self.path)
        if address in ERRORS:
            return self.reply(ERRORS[address], b"")
        if address.endswith("/busy.bin") and "resolve" in address and FakeWeb.busy:
            self.send_response(429)
            self.send_header("RateLimit", '"resolvers";r=0;t=2')
            self.send_header("Content-Length", "0")
            return self.end_headers()
        data = FILES.get(address, PAGE)
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        for name, value in HEADERS.get(address, {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    do_HEAD = do_GET

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.do_GET()


class SitesTest(Aria2Test):
    web = FakeWeb

    @classmethod
    def setUpClass(cls):
        cls.prepare()
        cls.existing = cls.out / "birds.json"
        cls.existing.write_text("mine")
        for link in ("archive.org/details/one-file", "archive.org/details/many-files",
                     "archive.org/details/many-files/disc%201/b.txt", "archive.org/details/damaged",
                     "archive.org/details/nothing", "archive.org/details/library-book",
                     "huggingface.co/acme/tiny/blob/main/weights.bin",
                     "huggingface.co/datasets/acme/birds/blob/main/data/birds.json",
                     "huggingface.co/acme/private/blob/main/secret.bin",
                     "huggingface.co/acme/busy/blob/main/busy.bin",
                     "www.dropbox.com/scl/fi/abc/photo.jpg?rlkey=k1&dl=0",
                     "www.dropbox.com/scl/fi/gone/gone.zip?rlkey=k2&dl=0",
                     "github.com/acme/tool/blob/main/docs/guide.html"):
            cls.rpc("addUri", [f"http://{link}"])
        cls.waited = wait_until(lambda: cls.paused("busy.bin"))
        FakeWeb.busy = False
        cls.wait_for("map ñ (1).tif", "b.txt", "weights.bin", "niño.jpg", "guide.html", "busy.bin")
        wait_until(lambda: len(list(cls.out.glob("Download error*"))) == 6, 15)

    def saved(self, name):
        return (self.out / name).read_bytes()

    def test_internet_archive(self):
        self.assertTrue(self.saved("map ñ (1).tif") == DATA)
        self.assertEqual(self.saved("b.txt"), SMALL)

    def test_hugging_face(self):
        self.assertTrue(self.saved("weights.bin") == DATA)

    def test_dropbox(self):
        self.assertTrue(self.saved("niño.jpg") == DATA)

    def test_github_even_when_the_file_is_a_page(self):
        self.assertEqual(self.saved("guide.html"), b"<html>the real file</html>")

    def test_too_many_requests_waits_then_resumes(self):
        self.assertTrue(self.waited, "not shown as paused")
        self.assertEqual(self.saved("busy.bin"), SMALL)

    def test_never_touches_a_file_with_the_name_of_the_page(self):
        self.assertEqual(self.existing.read_text(), "mine")
        self.assertEqual(self.saved("birds (1).json"), SMALL)

    def test_only_the_damaged_download_is_left(self):
        left = [f.name for f in self.out.iterdir() if f.suffix in (".part", ".done", ".aria2")]
        self.assertEqual(len(left), 1, left)
        self.assertRegex(left[0], r"^damaged\.bin\.\w{6}\.part$")

    def test_problems_leave_a_note(self):
        notes = "\n".join(f.read_text("utf-8") for f in self.out.glob("Download error*"))
        for text in ("https://archive.org/details/many-files/disc%201/b.txt", "integrity check failed",
                     "no such item", "only for borrowing", "asks you to accept", "Dropbox gave no file"):
            self.assertIn(text, notes)
        for name in ("damaged.bin", "gone.zip", "many-files"):  # nor the web page with that name
            self.assertFalse((self.out / name).exists(), name)


class LinksTest(unittest.TestCase):
    def test_direct_links_are_left_alone(self):
        for link in ("https://archive.org/download/an-item/file.zip", "https://huggingface.co/acme/tiny",
                     "https://huggingface.co/acme/tiny/resolve/main/weights.bin",
                     "https://www.dropbox.com/scl/fi/abc/photo.jpg?rlkey=k1&dl=1",
                     "https://github.com/acme/tool/releases/download/v1/tool.zip",
                     "https://github.com/acme/tool/raw/main/a.txt", "https://github.com/acme/tool",
                     "https://example.com/github.com/acme/tool/blob/main/a.txt",
                     "https://archive.org.example.com/details/an-item"):
            self.assertIsNone(find(link), link)

    def test_links_are_understood(self):
        self.assertEqual(archive.parse("https://archive.org/details/an-item/cd%201/a.mp3?start=3"),
                         {"item": "an-item", "file": "cd 1/a.mp3"})
        self.assertEqual(archive.parse("https://archive.org/download/an-item/"), {"item": "an-item", "file": ""})
        self.assertEqual(huggingface.parse("https://huggingface.co/datasets/acme/birds/blob/refs%2Fpr%2F1/a/b.csv"),
                         {"kind": "datasets/", "repo": "acme/birds", "revision": "refs%2Fpr%2F1", "path": "a/b.csv"})
        self.assertEqual(dropbox.parse("https://www.dropbox.com/scl/fo/abc/h?rlkey=k&e=1&dl=0")["url"],
                         "https://www.dropbox.com/scl/fo/abc/h?rlkey=k&e=1&dl=1")
        self.assertEqual(github.parse("https://github.com/acme/tool/blob/feat/x/a%20b.txt#L3"),
                         {"repo": "acme/tool", "path": "feat/x/a%20b.txt"})


if __name__ == "__main__":
    unittest.main()
