"""aria2 hook: turns links to download pages into real downloads.

aria2 runs this when a download completes or fails (arguments: event, gid).
1. A link from a known site first downloads as a small web page. The hook spots
   it and queues the real file in the same aria2, so your aria2 UI shows it.
2. When that file completes, the hook decrypts and verifies it.
3. If it fails (temporary URLs expire), it asks for a new URL and resumes.
4. If the site's transfer quota runs out, the download stays paused in the UI
   with a label and is tried again when the site says it renews, or
   every hour if it does not say. After a restart, press play on it.
Other downloads are left alone. Problems go to hook.log and to a .txt next to
the file.
"""
import json
import os
import re
import secrets
import sys
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

import sites
from sites import SITES, SiteError

ARIA2 = Path.home() / ".aria2"
STATE = Path(os.environ.get("LINKHOOK_STATE", ARIA2 / "linkhook"))
PENDING = STATE / "pending"
MAX_RETRIES = 3
RETRY_WAIT = float(os.environ.get("LINKHOOK_RETRY_WAIT", 3))  # seconds, longer each time
QUOTA_WAIT = 3600  # when the site does not say how long
QUOTA_MARGIN = float(os.environ.get("LINKHOOK_QUOTA_MARGIN", 30))
MAX_WAITS = 24


def log(text):
    with open(STATE / "hook.log", "a", encoding="utf-8") as file:
        file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")


def report(folder, label, error):
    log(f"ERROR {label}: {error}")
    note = Path(folder) / f"Download error - {label}.txt"
    note.write_text(f"{label}: {error}\n", encoding="utf-8")


# --- aria2 -------------------------------------------------------------------

def read_conf():
    """aria2's own configuration: it has the RPC port and secret."""
    if "ARIA2_CONF" in os.environ:
        paths = [Path(os.environ["ARIA2_CONF"])]
    else:
        paths = [ARIA2 / "aria2-rpc.conf", ARIA2 / "aria2.conf"]
    for path in paths:
        if path.exists():
            lines = [line.split("=", 1) for line in path.read_text("utf-8").splitlines()
                     if "=" in line and not line.lstrip().startswith("#")]
            conf = {key.strip(): value.strip() for key, value in lines}
            if conf.get("enable-rpc") == "true":
                return conf
    raise RuntimeError("no aria2 configuration with enable-rpc=true; set ARIA2_CONF to its path")


def rpc(method, *params):
    conf = read_conf()
    token = [f"token:{conf['rpc-secret']}"] if conf.get("rpc-secret") else []
    body = json.dumps({"jsonrpc": "2.0", "id": "linkhook", "method": f"aria2.{method}",
                       "params": token + list(params)}).encode()
    url = f"http://127.0.0.1:{conf.get('rpc-listen-port', '6800')}/jsonrpc"
    with urllib.request.urlopen(urllib.request.Request(url, body), timeout=15) as response:
        return json.load(response)["result"]


def status_of(gid):
    try:
        return rpc("tellStatus", gid, ["status"])["status"]
    except urllib.error.HTTPError:  # aria2 forgets a paused download once removed
        return "removed"


def queue(job, url, pause=False):
    """Save the job before adding it: a fast download could finish first."""
    gid = secrets.token_hex(8)
    job_file = PENDING / f"{gid}.json"
    job_file.write_text(json.dumps(job), encoding="utf-8")
    try:
        rpc("addUri", [url], {"gid": gid, "dir": job["dir"], "out": job["out"], "continue": "true",
                              "auto-file-renaming": "false", "split": "4",
                              "max-connection-per-server": "4",
                              "pause": "true" if pause else "false"})
    except BaseException:
        job_file.unlink()
        raise
    return gid


# --- steps -------------------------------------------------------------------

def is_page(path):
    if not path.is_file() or path.stat().st_size > 100_000:
        return False
    return b"<html" in path.read_bytes()[:500].lower()


def start(gid, page, key, uri):
    link = SITES[key].parse(uri)
    file = SITES[key].resolve(link)
    queue({"site": key, "link": link, "name": file["name"], "size": file["size"],
           "dir": str(page.parent), "out": f"{file['name']}.{secrets.token_hex(3)}.{key}.enc",
           "retries": 0, "waits": 0}, file["url"])
    page.unlink()
    rpc("removeDownloadResult", gid)
    log(f"queued {file['name']}")


def publish(part, folder, name):
    """Give the finished file its name without ever replacing another one."""
    base, n = Path(name), 0
    while True:
        final = folder / (f"{base.stem} ({n}){base.suffix}" if n else name)
        try:
            open(final, "x").close()
        except FileExistsError:
            n += 1
            continue
        os.replace(part, final)
        return final


def rename_partial(job, out):
    """Change the name the UI shows, keeping what is already downloaded."""
    folder = Path(job["dir"])
    for suffix in ("", ".aria2"):
        old = folder / (job["out"] + suffix)
        if old.exists():
            old.rename(folder / (out + suffix))
    job["out"] = out


def without_label(out):
    return re.sub(r"^\[quota used up, next try [\d.]+\] ", "", out)


def finish(job):
    folder = Path(job["dir"])
    source = folder / job["out"]
    part = source.with_suffix(".part")
    try:
        if source.stat().st_size != job["size"]:
            raise SiteError("the downloaded size does not match")
        SITES[job["site"]].finish(source, part, job["link"], job["size"])
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    final = publish(part, folder, job["name"])
    source.unlink()
    log(f"saved and verified {final}")


def retry(gid, job):
    """Queue a failed download again. Returns its new gid if it must wait for the quota."""
    site = SITES[job["site"]]
    reason = rpc("tellStatus", gid, ["errorMessage"]).get("errorMessage", "")
    quota = site.is_quota(reason)
    if quota and job["waits"] >= MAX_WAITS:
        raise SiteError("the site's transfer quota did not renew. Paste the link again later")
    if not quota and job["retries"] >= MAX_RETRIES:
        raise SiteError(f"failed {MAX_RETRIES + 1} times. Paste the link again later. {reason}")
    if quota:
        job["waits"] += 1
        job["retries"] = 0
    else:
        job["retries"] += 1
        time.sleep(RETRY_WAIT * job["retries"])
    url = site.resolve(job["link"])["url"]
    if quota:  # the UI shows no reason for a pause, only the file name
        left = site.quota_seconds(url, job["size"])
        job["wait"] = QUOTA_WAIT if left is None else min(left, 24 * 3600) + QUOTA_MARGIN
        next_try = time.strftime("%H.%M", time.localtime(time.time() + job["wait"]))
        rename_partial(job, f"[quota used up, next try {next_try}] {without_label(job['out'])}")
    new = queue(job, url, pause=quota)
    rpc("removeDownloadResult", gid)
    log(f"quota used up, waiting ({job['waits']}) {job['name']}" if quota
        else f"retry {job['retries']} {job['name']}")
    return new if quota else None


def wait_for_quota(gid, job):
    """Sleep, then swap the paused download for one with a fresh URL (they expire)."""
    job_file = PENDING / f"{gid}.json"
    wait = job["wait"]
    for _ in range(MAX_WAITS):
        time.sleep(wait)
        wait = QUOTA_WAIT
        status = status_of(gid)
        if status == "removed":  # deleted from the UI's list
            job_file.unlink(missing_ok=True)
        if status != "paused":  # deleted, or the user already pressed play
            return
        try:
            url = SITES[job["site"]].resolve(job["link"])["url"]
            break
        except (SiteError, OSError) as error:  # for example, no internet right now
            log(f"still waiting {job['name']}: {error}")
    else:
        return
    rpc("forceRemove", gid)
    for _ in range(50):  # two downloads must never write the same file
        if status_of(gid) == "removed":
            break
        time.sleep(0.1)
    rename_partial(job, without_label(job["out"]))
    queue(job, url)
    job_file.unlink(missing_ok=True)
    log(f"trying again {job['name']}")


def main(event, gid):
    PENDING.mkdir(parents=True, exist_ok=True)
    job_file = PENDING / f"{gid}.json"
    if job_file.exists():
        job = json.loads(job_file.read_text("utf-8"))
        waiting = None
        try:
            if event == "complete":
                finish(job)
            else:
                waiting = retry(gid, job)
        except Exception as error:
            report(job["dir"], job["name"], error)
        job_file.unlink()
        if waiting:
            wait_for_quota(waiting, job)
    elif event == "complete":
        files = rpc("tellStatus", gid, ["files"])["files"]
        uri = next((u["uri"] for u in files[0]["uris"] if sites.find(u["uri"])), None)
        page = Path(files[0]["path"])
        if uri and is_page(page):
            try:
                start(gid, page, sites.find(uri), uri)
            except Exception as error:
                report(page.parent, page.name, error)


if __name__ == "__main__":
    try:
        main(sys.argv[1], sys.argv[2])
    except Exception:
        log(traceback.format_exc())
