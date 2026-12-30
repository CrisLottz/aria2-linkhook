"""MEGA public file links, without an account.

MEGA stores files encrypted. A link holds the file's id and, after the #, its key.
The API gives a temporary URL of the encrypted file; it is decrypted here
(AES-128-CTR) and checked against the MAC that comes inside the key.
"""
import base64
import json
import os
import re
import struct
import urllib.error
import urllib.request

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from . import SiteError, safe_name

API = os.environ.get("LINKHOOK_MEGA_API", "https://g.api.mega.co.nz/cs")
HOST = re.compile(r"https?://(?:www\.)?mega(?:\.co)?\.nz/")
LINK = re.compile(HOST.pattern + r"(?:file/([\w-]{8})#|#!([\w-]{8})!)([\w-]{43})(?![\w-])")
ERRORS = {-2: "invalid link", -3: "MEGA is busy, try again", -4: "too many requests, wait a bit",
          -9: "file not found (deleted?)", -16: "file blocked (its owner's account is suspended)",
          -17: "transfer quota used up, wait for it to renew",
          -18: "temporarily unavailable, try later"}


def owns(uri):
    return bool(HOST.match(uri))


def parse(uri):
    link = LINK.match(uri)
    if not link:
        raise SiteError("not a complete file link: it needs the part after the #, "
                        "and folders are not supported yet")
    return {"handle": link[1] or link[2], "key": link[3]}


def resolve(link):
    body = json.dumps([{"a": "g", "g": 1, "ssl": 2, "p": link["handle"]}]).encode()
    request = urllib.request.Request(f"{API}?id=1", body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.load(response)
    info = data[0] if isinstance(data, list) else data
    code = info.get("e") if isinstance(info, dict) else info
    if code:
        raise SiteError(ERRORS.get(code, f"MEGA API error {code}"))
    if not info.get("g"):
        raise SiteError("MEGA gave no download URL")
    return {"url": info["g"], "name": _file_name(info["at"], link["key"]), "size": info["s"]}


def is_quota(reason):
    return "status=509" in reason


def quota_seconds(url, size):
    """MEGA says it when it refuses the whole file, which is what aria2 asks for."""
    request = urllib.request.Request(url, headers={"Range": f"bytes=0-{size - 1}"})
    try:
        urllib.request.urlopen(request, timeout=30).close()
    except urllib.error.HTTPError as error:
        left = error.headers.get("X-MEGA-Time-Left", "")
        return int(left) if left.isdecimal() else None
    except OSError:
        pass
    return None


def finish(source, target, link, hash):  # MEGA's check comes inside the key
    aes, nonce, mac = _split_key(link["key"])
    ctr = Cipher(algorithms.AES(aes), modes.CTR(nonce + bytes(8))).decryptor()
    ecb = Cipher(algorithms.AES(aes), modes.ECB()).encryptor()
    total = bytes(16)
    with open(source, "rb") as src, open(target, "wb") as dst:
        for length in _chunk_sizes():
            block = src.read(length)
            if not block:
                break
            plain = ctr.update(block)
            dst.write(plain)
            cbc = Cipher(algorithms.AES(aes), modes.CBC(nonce * 2)).encryptor()
            chunk_mac = cbc.update(plain + bytes(-len(plain) % 16))[-16:]
            total = ecb.update(_xor(total, chunk_mac))
    a, b, c, d = struct.unpack(">4I", total)
    if struct.pack(">2I", a ^ b, c ^ d) != mac:
        raise SiteError("integrity check failed: the download is damaged")


def _b64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _xor(a, b):
    return bytes(x ^ y for x, y in zip(a, b))


def _split_key(key):
    """The link's 32 bytes pack the AES key (masked), the nonce and the expected MAC."""
    raw = _b64(key)
    return _xor(raw[:16], raw[16:]), raw[16:24], raw[24:]


def _file_name(attributes, key):
    decryptor = Cipher(algorithms.AES(_split_key(key)[0]), modes.CBC(bytes(16))).decryptor()
    text = decryptor.update(_b64(attributes)) + decryptor.finalize()
    if not text.startswith(b'MEGA{"'):
        raise SiteError("wrong key: copy the whole link, including what follows the #")
    return safe_name(json.loads(text[4:].rstrip(b"\0").decode("utf-8"))["n"])


def _chunk_sizes():
    """MEGA's MAC chunks: 128 KB, 256 KB ... 1 MB, then always 1 MB."""
    n = 1
    while True:
        yield min(n, 8) * 128 * 1024
        n += 1
