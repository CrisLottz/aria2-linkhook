"""Hugging Face: the page of a file in a model, a dataset or a space.

https://huggingface.co/[datasets/|spaces/]<repo>/blob/<revision>/<file>. The Hub's API
gives the size and a hash: SHA-256 for large files, git's own hash for the rest.
"""
import json
import re
from urllib.parse import quote, unquote

from . import SCHEME, SiteError, ask, safe_name
from . import check_hash as finish, is_quota, quota_seconds  # noqa: F401

LINK = re.compile(r"https?://(?:www\.)?(?:huggingface\.co|hf\.co)/(datasets/|spaces/)?"
                  r"([\w.-]+(?:/[\w.-]+)?)/blob/([^/?#]+)/([^?#]+)")


def owns(uri):
    return bool(LINK.match(uri))


def parse(uri):
    kind, repo, revision, path = LINK.match(uri).groups()
    return {"kind": kind or "models/", "repo": repo, "revision": revision, "path": unquote(path)}


def resolve(link):
    kind, repo, revision, path = (link[key] for key in ("kind", "repo", "revision", "path"))
    try:
        with ask(f"{SCHEME}://huggingface.co/api/{kind}{repo}/paths-info/{revision}",
                 data={"paths": [path]}) as response:
            found = [item for item in json.load(response) if item["type"] == "file"]
    except SiteError as error:
        if error.status in (401, 403):  # it does not say if a repository is private or does not exist
            raise SiteError("this repository does not exist, is private or asks you to accept its "
                            "terms: open it in your browser") from None
        raise
    if not found:
        raise SiteError(f"the repository has no file called {path}")
    file = found[0]
    folder = "" if kind == "models/" else kind
    return {"url": f"{SCHEME}://huggingface.co/{folder}{repo}/resolve/{revision}/{quote(path)}",
            "name": safe_name(path.rsplit("/", 1)[-1]), "size": file["size"],
            "hash": f"sha256:{file['lfs']['oid']}" if file.get("lfs") else f"git:{file['oid']}"}
