"""The sites the hook knows. To add one, write a module like mega.py and list it here.

A site module has:
  owns(uri)               True if the link belongs to this site
  parse(uri)              the link as a JSON-friendly dict, or raises SiteError
  resolve(link)           {"url", "name", "size"} of the real file, or raises SiteError
  finish(source, target, link, size)
                          turns the downloaded file into the final one and checks it
  is_quota(reason)        True if aria2's error message means the site's quota ran out
  quota_seconds(url, size)
                          seconds until the quota renews, or None if the site does not say
"""
import re


class SiteError(Exception):
    """A problem to explain to the user."""


def safe_name(name):
    """A file name from a site, made safe for any folder on Windows and Linux."""
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).rstrip(". ")
    if not name or re.match(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\.|$)", name):
        name = "_" + name
    return name


from . import mega  # noqa: E402  (sites import the helpers above)

SITES = {"mega": mega}


def find(uri):
    return next((key for key, site in SITES.items() if site.owns(uri)), None)
