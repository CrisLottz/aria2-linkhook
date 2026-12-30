<h1 align="center">aria2-linkhook</h1>

<p align="center">
  <b>Paste a link to a download page in aria2 and get the real file.</b><br>
  Some sites hand aria2 a small web page instead of the download.<br>
  This hook notices, queues the real file in the same list, then decrypts and verifies it.
</p>

<p align="center">
  <img alt="Status: in development" src="https://img.shields.io/badge/status-in%20development-8C1D33?style=flat-square">
  <a href="https://github.com/CrisLottz/aria2-linkhook/actions/workflows/ci.yml"><img alt="Checks" src="https://img.shields.io/github/actions/workflow/status/CrisLottz/aria2-linkhook/ci.yml?branch=main&label=checks&style=flat-square"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/github/license/CrisLottz/aria2-linkhook?style=flat-square&color=8C1D33"></a>
  <img alt="Windows and Linux" src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux-8C1D33?style=flat-square">
</p>

<p align="center">
  <a href="https://www.python.org"><img alt="Python" src="https://img.shields.io/badge/Python-2A2E35?style=for-the-badge&logo=python&logoColor=ECE7DC"></a>
  <a href="https://aria2.github.io"><img alt="aria2" src="https://img.shields.io/badge/aria2-2A2E35?style=for-the-badge"></a>
</p>

<p align="center">
  <a href="#set-it-up">Set it up</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#add-a-site">Add a site</a> ·
  <a href="#roadmap">Roadmap</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

> [!NOTE]
> **Work in progress.** Complete downloads from the real MEGA work. Resuming on its own after the transfer quota runs out is tested against a fake MEGA, restarts included; with the real one it is still to be confirmed ([#13](https://github.com/CrisLottz/aria2-linkhook/issues/13)).

## Sites

| Site | Works | Not yet |
|---|---|---|
| MEGA | Public file links, without an account | Folders, signing in to your account ([#2](https://github.com/CrisLottz/aria2-linkhook/issues/2)) |
| Internet Archive | The page of a file, or of an item with a single one. With several, it gives you their links to choose | Items for borrowing |
| Hugging Face | The page of a file in a model, a dataset or a space | Repositories that ask you to accept their terms ([#16](https://github.com/CrisLottz/aria2-linkhook/issues/16)) |
| Dropbox | Shared links to files, and to folders as a zip | Links with a password |
| GitHub | The page of a file in a public repository | Private repositories |

More sites are planned ([#3](https://github.com/CrisLottz/aria2-linkhook/issues/3)). It works with any aria2 UI that talks to a local aria2, such as AriaNg or the Aria2 Explorer browser extension.

## Set it up

You need [aria2](https://aria2.github.io) running with RPC enabled, and Python 3.10 or newer as `python` (Windows) or `python3` (Linux).

1. Get the code and its one dependency:

   ```
   git clone https://github.com/CrisLottz/aria2-linkhook
   python -m pip install -r aria2-linkhook/requirements.txt
   ```

2. Add two lines to your aria2 configuration, with the full path to the folder. On Linux, use the `.sh` files.

   ```
   on-download-complete=C:/path/to/aria2-linkhook/on_complete.cmd
   on-download-error=C:/path/to/aria2-linkhook/on_error.cmd
   ```

3. So that downloads waiting for a quota continue after a restart, make aria2 keep its list, and run `on_start.cmd` (`on_start.sh` on Linux) after whatever starts aria2, for example in the same startup script. It leaves at once if nothing is waiting.

   ```
   input-file=C:/path/to/aria2.session
   save-session=C:/path/to/aria2.session
   ```

   aria2 does not start if the `input-file` does not exist: create it empty the first time.

4. Restart aria2.

Two options worth checking in your aria2 configuration:

- **`continue=true` replaces files.** With it, aria2 writes over a file of yours that has the same name as the new download, with or without this hook. Remove the line and it saves `file.1.zip` instead; downloads still resume.
- **"Unreachable network" errors** usually mean that aria2 tries IPv6 and your connection has none: add `disable-ipv6=true`.

The hook looks for `~/.aria2/aria2-rpc.conf` and then `~/.aria2/aria2.conf`. If yours is somewhere else, set the `ARIA2_CONF` environment variable to its path. It reads the RPC port and secret from that file and only uses them to talk to aria2 on your own PC.

Then paste a complete link in your aria2 UI, including the part after the `#`.

## How it works

1. aria2 downloads the link and gets a small web page. The hook recognizes the site and asks it for the real file.
2. The real file appears in your list as `name.zip.ab12cd.part`, with its normal progress.
3. When it finishes, the hook checks it and saves it as `name.zip`. MEGA's files are also decrypted. It never replaces a file you already have. Your list keeps showing the `.part` name.

The check uses what each site publishes: MEGA, the Internet Archive and Hugging Face give a hash of the file; Dropbox and GitHub, only its size.

If something goes wrong:

- **The temporary URL expired:** it gets a new one and resumes, up to 3 times.
- **The site's transfer quota ran out:** the download stays paused in your list as `[quota used up, next try 06.11] name.zip…` and is tried again when the site says the quota renews, or every hour if it does not say. It waits for the quota; it does not get around it. The time is saved, so the wait goes on after a restart. Press play to try sooner, or delete it to cancel.
- **Anything else:** it leaves a `Download error - name.txt` next to the download.

While decrypting a MEGA file, it needs free space for a second copy. The log and the waiting downloads are in `~/.aria2/linkhook`. They hold file names and link keys, so check them before sharing.

## Add a site

Each site is one module in [`sites/`](sites). [`sites/__init__.py`](sites/__init__.py) lists the six functions it needs, and has three of them ready for sites that give the file as it is: [`sites/github.py`](sites/github.py) is the shortest example, and [`sites/mega.py`](sites/mega.py) the one with everything. Sites must work with links you are allowed to open: no getting around paywalls, logins or quotas.

## Roadmap

- [x] Confirm complete downloads from the real MEGA ([#1](https://github.com/CrisLottz/aria2-linkhook/issues/1))
- [ ] Confirm that a real quota wait resumes ([#13](https://github.com/CrisLottz/aria2-linkhook/issues/13))
- [ ] Use your own MEGA account, optional ([#2](https://github.com/CrisLottz/aria2-linkhook/issues/2))
- [x] Internet Archive ([#17](https://github.com/CrisLottz/aria2-linkhook/issues/17)), Hugging Face ([#18](https://github.com/CrisLottz/aria2-linkhook/issues/18)), Dropbox and GitHub ([#19](https://github.com/CrisLottz/aria2-linkhook/issues/19))
- [ ] Sites that need your own key ([#16](https://github.com/CrisLottz/aria2-linkhook/issues/16)): Google Drive, pixeldrain, Gofile and [others](https://github.com/CrisLottz/aria2-linkhook/issues/3)
- [x] Continue waiting downloads after a restart ([#4](https://github.com/CrisLottz/aria2-linkhook/issues/4))
- [ ] Clean up after a deleted download ([#5](https://github.com/CrisLottz/aria2-linkhook/issues/5))
- [ ] An installer, and a demo in this README ([#6](https://github.com/CrisLottz/aria2-linkhook/issues/6))

## Development

```
python -m unittest -v
```

The tests start their own aria2 and fake versions of the sites with random files, so they need no internet and do not touch your aria2.

## More projects

<table>
  <tr>
    <td width="33%" valign="top">
      <a href="https://github.com/CrisLottz/herdr-dashboard"><img src="https://raw.githubusercontent.com/CrisLottz/herdr-dashboard/main/docs/brand/herdr-dashboard_social_preview.jpg" alt="herdr-dashboard"></a><br>
      <a href="https://github.com/CrisLottz/herdr-dashboard"><b>herdr-dashboard</b></a><br>
      A Herdr plugin: your agents, dev ports, worktrees and system stats, live.
    </td>
    <td width="33%" valign="top">
      <a href="https://github.com/CrisLottz/wayfinder"><img src="https://raw.githubusercontent.com/CrisLottz/wayfinder/main/docs/brand/wayfinder_social_preview.jpg" alt="Wayfinder"></a><br>
      <a href="https://github.com/CrisLottz/wayfinder"><b>Wayfinder</b></a><br>
      A local voice agent for the Windows desktop.
    </td>
    <td width="33%" valign="top">
      <a href="https://github.com/CrisLottz/vaultscapes"><img src="https://raw.githubusercontent.com/CrisLottz/vaultscapes/main/docs/brand/vaultscapes_social_preview.jpg" alt="Vaultscapes"></a><br>
      <a href="https://github.com/CrisLottz/vaultscapes"><b>Vaultscapes</b></a><br>
      Your Obsidian vault as a galaxy, a brain or a synoptic chart.
    </td>
  </tr>
</table>

## License

[MIT](LICENSE). Not affiliated with aria2 or with any of the sites.
