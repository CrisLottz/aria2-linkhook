"""aria2 hook: turns links to download pages into real downloads.

aria2 runs this when a download completes or fails (arguments: event, gid).
Whatever starts aria2 also runs it once, with the argument "start".
1. A link from a known site first downloads as a small web page. The hook spots
   it and queues the real file in the same aria2, so your aria2 UI shows it.
2. When that file completes, the hook verifies it, decrypts it if the site encrypts
   its files, and gives it its name.
3. If it fails (temporary URLs expire), it asks for a new URL and resumes.
4. If the site's transfer quota runs out, the download stays paused in the UI
   with a label and is tried again when the site says it renews, or
   every hour if it does not say. The time is saved, so it survives a restart.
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
POLL = float(os.environ.get("LINKHOOK_POLL", 15))  # seconds between looks at what is waiting
MAX_PAGE = 5_000_000  # bytes; the pages of some sites are over 300 KB
MAX_LOST = 10  # looks without an answer before deciding that aria2 is closed


def log(text):
    with open(STATE / "hook.log", "a", encoding="utf-8") as file:
        file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")


def report(folder, label, error):
    log(f"ERROR {label}: {str(error).splitlines()[0]}")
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


def save_session():
    """aria2 saves its list once a minute. If the PC shuts down before that, it
    forgets what was just queued, so ask it to save now."""
    try:
        rpc("saveSession")
    except urllib.error.HTTPError:  # aria2 runs without save-session
        pass


def save_job(gid, job):
    """Replace the file in one step: another hook process may be reading it."""
    temp = PENDING / f"{gid}.tmp"
    temp.write_text(json.dumps(job), encoding="utf-8")
    os.replace(temp, PENDING / f"{gid}.json")


def queue(job, url, pause=False):
    """Save the job before adding it: a fast download could finish first. One that
    waits is saved after: until aria2 has it, it would look deleted from the list."""
    gid = secrets.token_hex(8)
    if not pause:
        save_job(gid, job)
    try:
        rpc("addUri", [url], {"gid": gid, "dir": job["dir"], "out": job["out"], "continue": "true",
                              "auto-file-renaming": "false", "split": "4",
                              "max-connection-per-server": "4",
                              "pause": "true" if pause else "false"})
    except BaseException:
        (PENDING / f"{gid}.json").unlink(missing_ok=True)
        raise
    if pause:
        save_job(gid, job)


# --- steps -------------------------------------------------------------------

def is_page(path):
    if not path.is_file() or path.stat().st_size > MAX_PAGE:
        return False
    with open(path, "rb") as file:
        return b"<html" in file.read(2000).lower()


def start(gid, page, key, uri):
    link = SITES[key].parse(uri)
    file = SITES[key].resolve(link)
    queue({"site": key, "link": link, "name": file["name"], "size": file["size"],
           "hash": file.get("hash"), "dir": str(page.parent),
           "out": f"{file['name']}.{secrets.token_hex(3)}.part",
           "retries": 0, "waits": 0}, file["url"])
    page.unlink()
    rpc("removeDownloadResult", gid)
    save_session()
    log(f"queued {file['name']}")


def publish(done, folder, name):
    """Give the finished file its name without ever replacing another one."""
    base, n = Path(name), 0
    while True:
        final = folder / (f"{base.stem} ({n}){base.suffix}" if n else name)
        try:
            open(final, "x").close()
        except FileExistsError:
            n += 1
            continue
        os.replace(done, final)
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
    done = source.with_suffix(".done")
    try:
        if job["size"] is not None and source.stat().st_size != job["size"]:
            raise SiteError("the downloaded size does not match")
        SITES[job["site"]].finish(source, done, job["link"], job.get("hash"))
    except BaseException:
        done.unlink(missing_ok=True)
        raise
    final = publish(done, folder, job["name"])
    source.unlink(missing_ok=True)
    log(f"saved and verified {final}")


def retry(gid, job):
    """Queue a failed download again, paused if it must wait for the quota."""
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
        wait = QUOTA_WAIT if left is None else min(left, 24 * 3600) + QUOTA_MARGIN
        job["until"] = time.time() + wait
        next_try = time.strftime("%H.%M", time.localtime(job["until"]))
        rename_partial(job, f"[quota used up, next try {next_try}] {without_label(job['out'])}")
    queue(job, url, pause=quota)
    rpc("removeDownloadResult", gid)
    save_session()
    log(f"quota used up, waiting ({job['waits']}) {job['name']}" if quota
        else f"retry {job['retries']} {job['name']}")


# --- waiting for a quota -------------------------------------------------------

def waiting():
    """Every download that waits for a quota, whichever process paused it: {gid: job}."""
    jobs = {}
    for file in PENDING.glob("*.json"):
        try:
            job = json.loads(file.read_text("utf-8"))
        except (OSError, ValueError):  # it finished just now, or a power cut damaged it
            continue
        if "until" in job:
            jobs[file.stem] = job
    return jobs


def attend(gid, job):
    """When its time comes, swap a paused download for one with a fresh URL (they expire)."""
    job_file, name, status = PENDING / f"{gid}.json", job["name"], status_of(gid)
    if status == "removed":
        job_file.unlink(missing_ok=True)
        log(f"not in the list anymore, stopped waiting {name}")
        return
    if status != "paused":  # the user pressed play: from here on it is a normal download
        del job["until"]
        if job_file.exists():
            save_job(gid, job)
        log(f"resumed by hand, stopped waiting {name}")
        return
    if time.time() < job["until"]:
        return
    try:
        url = SITES[job["site"]].resolve(job["link"])["url"]
    except (SiteError, OSError) as error:  # for example, no internet right now
        job["waits"] += 1
        if job["waits"] > MAX_WAITS:
            del job["until"]
            report(job["dir"], name, f"stopped waiting for the quota. Paste the link again later. {error}")
        else:
            job["until"] = time.time() + QUOTA_WAIT
            log(f"still waiting {name}: {error}")
        save_job(gid, job)
        return
    rpc("forceRemove", gid)
    for _ in range(50):  # two downloads must never write the same file
        if status_of(gid) == "removed":
            break
        time.sleep(0.1)
    del job["until"]
    try:
        rename_partial(job, without_label(job["out"]))
        queue(job, url)
        log(f"trying again {name}")
    except Exception as error:  # it is not in the list anymore, so tell the user
        report(job["dir"], name, error)
    job_file.unlink(missing_ok=True)
    save_session()


def lock():
    """An open file only one process can hold, or None. The system frees it if we die."""
    file = open(STATE / "waiting.lock", "a")
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        file.close()
        return None
    return file


def look_after():
    """Attend every waiting download until none is left. False if aria2 is closed.

    It compares clock times instead of sleeping until the next try, so a PC that
    was suspended or restarted does not delay it."""
    lost = 0
    while jobs := waiting():
        try:
            for gid, job in jobs.items():
                attend(gid, job)
            lost = 0
        except OSError as error:
            lost += 1
            if lost == MAX_LOST:
                log(f"aria2 does not answer, {len(jobs)} still waiting until it starts: {error}")
                return False
        time.sleep(POLL)
    return True


def watch():
    """One process at a time looks after everything that waits; the others leave."""
    while waiting():
        guard = lock()
        if not guard:
            return
        with guard:
            if not look_after():
                return


def main(event, gid):
    job_file = PENDING / f"{gid}.json"
    if job_file.exists():
        job = json.loads(job_file.read_text("utf-8"))
        try:
            if event == "complete":
                finish(job)
            else:
                retry(gid, job)
        except Exception as error:
            report(job["dir"], job["name"], error)
        job_file.unlink()
    elif event == "complete":
        files = rpc("tellStatus", gid, ["files"])["files"]
        uri = next((u["uri"] for u in files[0]["uris"] if sites.find(u["uri"])), None)
        page = Path(files[0]["path"])
        if uri and is_page(page):
            try:
                start(gid, page, sites.find(uri), uri)
            except Exception as error:
                report(page.parent, page.name, error)
                page.unlink(missing_ok=True)  # it can be called file.zip and not be one


if __name__ == "__main__":
    PENDING.mkdir(parents=True, exist_ok=True)
    try:
        if sys.argv[1] != "start":
            main(sys.argv[1], sys.argv[2])
        watch()
    except Exception:
        log(traceback.format_exc())
