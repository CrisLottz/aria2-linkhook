"""GitHub: the page of a file in a public repository.

https://github.com/<owner>/<repo>/blob/<branch>/<file>. The same link with /raw/
gives the file, also when Git LFS keeps it. Release files need no help.
"""
import re
from urllib.parse import unquote

from . import SCHEME, ask, safe_name, size_of
from . import check_hash as finish, is_quota, quota_seconds  # noqa: F401

LINK = re.compile(r"https?://(?:www\.)?github\.com/([\w.-]+/[\w.-]+)/blob/([^?#]+/[^?#]+)")


def owns(uri):
    return bool(LINK.match(uri)) and "raw=" not in uri


def parse(uri):
    repo, path = LINK.match(uri).groups()
    return {"repo": repo, "path": path}


def resolve(link):
    url = f"{SCHEME}://github.com/{link['repo']}/raw/{link['path']}"
    with ask(url, "HEAD") as response:
        size = size_of(response.headers)
    return {"url": url, "name": safe_name(unquote(link["path"].rsplit("/", 1)[-1])), "size": size}
