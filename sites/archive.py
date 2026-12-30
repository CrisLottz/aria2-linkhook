"""Internet Archive: the page of an item, or of one of its files.

https://archive.org/details/<item>[/<file>]. The metadata API lists the files with
their size and SHA-1. An item can have many: if the link does not name one and
there is no single obvious one, the note lists them instead of downloading all.
"""
import json
import re
from urllib.parse import quote, unquote

from . import SCHEME, SiteError, ask, safe_name
from . import check_hash as finish, is_quota, quota_seconds  # noqa: F401

LINK = re.compile(r"https?://(?:www\.)?archive\.org/"
                  r"(?:details/([\w.-]+)(?:/([^?#]*))?|download/([\w.-]+)/?)(?:[?#].*)?$")
ABOUT_THE_ITEM = {"Metadata", "Item Tile", "Thumbnail", "Archive BitTorrent", "BitTorrent"}
LISTED = 30


def owns(uri):
    return bool(LINK.match(uri))


def parse(uri):
    link = LINK.match(uri)
    return {"item": link[1] or link[3], "file": unquote(link[2] or "").strip("/")}


def resolve(link):
    item = link["item"]
    with ask(f"{SCHEME}://archive.org/metadata/{item}") as response:
        data = json.load(response)
    about = data.get("metadata", {})
    if data.get("is_dark") or not data.get("files"):
        raise SiteError("the Internet Archive has no such item, or it is not available anymore")
    if about.get("mediatype") == "collection":
        raise SiteError("this is a collection of items: open it and paste the link of one")
    if about.get("access-restricted-item") == "true":
        raise SiteError("this item is only for borrowing on the site")
    file = _choose(data["files"], link)
    return {"url": f"{SCHEME}://archive.org/download/{item}/{quote(file['name'])}",
            "name": safe_name(file["name"].rsplit("/", 1)[-1]),
            "size": int(file["size"]) if "size" in file else None,
            "hash": f"sha1:{file['sha1']}" if "sha1" in file else None}


def _choose(files, link):
    if link["file"]:
        for file in files:
            if file["name"] == link["file"]:
                return file
        raise SiteError(f"the item has no file called {link['file']}")
    files = [file for file in files if file.get("format") not in ABOUT_THE_ITEM]
    originals = [file for file in files if file.get("source") == "original"]
    if len(originals) == 1:
        return originals[0]
    choices = [f"https://archive.org/details/{link['item']}/{quote(file['name'])}"
               for file in originals or files]
    if len(choices) > LISTED:
        choices[LISTED:] = [f"and {len(choices) - LISTED} more on the item's page"]
    raise SiteError("\n".join(["this item has several files. Paste the link of the one you want:", *choices]))
