"""Dropbox: shared links to a file, or to a folder, which comes as a zip.

The same link with dl=1 gives the file; Dropbox documents it:
https://help.dropbox.com/share/force-download. It publishes no hash of it.
"""
import re
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from . import SCHEME, SiteError, ask, safe_name, size_of
from . import check_hash as finish, is_quota, quota_seconds  # noqa: F401

LINK = re.compile(r"https?://(?:www\.)?dropbox\.com/(?:s|sh|scl/f[io])/")


def owns(uri):
    asked = dict(parse_qsl(urlsplit(uri).query))
    return bool(LINK.match(uri)) and asked.get("dl") != "1" and asked.get("raw") != "1"


def parse(uri):
    parts = urlsplit(uri)
    query = [(key, value) for key, value in parse_qsl(parts.query) if key != "dl"]
    return {"url": urlunsplit((SCHEME, parts.netloc, parts.path, urlencode([*query, ("dl", "1")]), ""))}


def resolve(link):
    with ask(link["url"], "HEAD") as response:
        headers = response.headers
    name = _file_name(headers)
    if not name:  # it answered with a page
        raise SiteError("Dropbox gave no file: the link is wrong, deleted or private")
    return {"url": link["url"], "name": safe_name(name), "size": size_of(headers)}


def _file_name(headers):
    """The filename* form keeps accents and other alphabets, so it goes first."""
    full = re.search(r"filename\*=UTF-8''([^;]+)", headers.get("Content-Disposition", ""), re.I)
    return unquote(full[1]) if full else headers.get_filename()
