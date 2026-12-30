"""The sites the hook knows. To add one, write a module like the others and list it here.

A site module has:
  owns(uri)               True for this site's download pages, not for links that already
                          give the file
  parse(uri)              the link as a JSON-friendly dict, or raises SiteError
  resolve(link)           {"url", "name", "size", "hash"} of the real file, or raises
                          SiteError. "size" is None if the site does not say it, and "hash"
                          ("sha256:1f2e...") can be missing
  finish(source, target, link, hash)
                          turns the downloaded file into the final one and checks it
  is_quota(reason)        True if aria2's error message means the site's quota ran out
  quota_seconds(url, size)
                          seconds until the quota renews, or None if the site does not say

A site that gives the file as it is takes the last three from here:
  from . import check_hash as finish, is_quota, quota_seconds
"""
import hashlib
import json
import os
import re
import urllib.error
import urllib.request

SCHEME = os.environ.get("LINKHOOK_SCHEME", "https")  # the tests use http and a fake web
PROBLEMS = {401: "the site asks for an account", 403: "the site does not allow this download",
            404: "not found: the link is wrong, deleted or private",
            429: "too many requests, try later"}


class SiteError(Exception):
    """A problem to explain to the user. status is the HTTP error behind it, if any."""

    def __init__(self, text, status=None):
        super().__init__(text)
        self.status = status


def safe_name(name):
    """A file name from a site, made safe for any folder on Windows and Linux."""
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).rstrip(". ")
    if not name or re.match(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\.|$)", name):
        name = "_" + name
    return name


# --- what the open sites share -------------------------------------------------

def ask(url, method="GET", data=None):
    """Ask the site something: the response, or a SiteError with the reason."""
    headers = {"User-Agent": "aria2-linkhook"}
    if data is not None:
        method, data = "POST", json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data, headers, method=method)
    try:
        return urllib.request.urlopen(request, timeout=30)
    except urllib.error.HTTPError as error:
        raise SiteError(PROBLEMS.get(error.code, f"the site answered with error {error.code}"),
                        error.code) from None


def size_of(headers):
    size = headers.get("Content-Length", "")
    return int(size) if size.isdecimal() else None


def check_hash(source, target, link, hash):
    """The file is already the final one: compare its hash, if the site gives one, and move it."""
    if hash:
        kind, expected = hash.split(":")
        digest = hashlib.sha1(b"blob %d\0" % os.path.getsize(source)) if kind == "git" \
            else hashlib.new(kind)
        with open(source, "rb") as file:
            while block := file.read(1 << 20):
                digest.update(block)
        if digest.hexdigest() != expected.lower():
            raise SiteError("integrity check failed: the download is damaged")
    os.replace(source, target)


def is_quota(reason):
    return "status=429" in reason


def quota_seconds(url, size):
    """The two usual ways to say it: Retry-After: 60, and RateLimit: "name";r=0;t=60."""
    request = urllib.request.Request(url, headers={"User-Agent": "aria2-linkhook"}, method="HEAD")
    try:
        urllib.request.urlopen(request, timeout=30).close()
    except urllib.error.HTTPError as error:
        left = re.match(r"\s*(\d+)\s*$", error.headers.get("Retry-After", "")) \
            or re.search(r";\s*t=(\d+)", error.headers.get("RateLimit", ""))
        return int(left[1]) if left else None
    except OSError:
        pass
    return None


from . import archive, dropbox, github, huggingface, mega  # noqa: E402  (they import the helpers above)

SITES = {"mega": mega, "archive": archive, "huggingface": huggingface, "dropbox": dropbox,
         "github": github}


def find(uri):
    return next((key for key, site in SITES.items() if site.owns(uri)), None)
