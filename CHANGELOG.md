# Changelog

One entry per version, newest first. No version is tagged yet: 0.1.0 comes once a real quota wait is seen to resume ([#13](https://github.com/CrisLottz/aria2-linkhook/issues/13)).

## Unreleased

- MEGA file links pasted in any aria2 UI download the real file, which is then decrypted and verified (#7).
- Expired URLs are renewed and the download resumes. When the transfer quota runs out it stays paused and is tried again (#7) when MEGA says it renews, or every hour if it does not say (#10, #11).
- While it waits for the quota, the name in the list says so and when the next try is (#8, #9).
- The wait survives a restart: the time of the next try is saved, aria2's list is saved as soon as something is queued, and `on_start` goes on with what was waiting (#4, #15).
- Logo, social preview, a demo video, and a README that starts by explaining what aria2 is and what the hook adds (#6, #25).
- Four sites more: Internet Archive, Hugging Face, Dropbox and GitHub file pages (#17, #18, #19, #24). The files are checked with the hash the site publishes, or with their size if it gives none.
- When a link can't be downloaded, only the note stays; the web page that had the file's name is deleted (#24).
- Downloads appear in the list as `name.zip.ab12cd.part` (#24).
- The log says why a wait ended: deleted from the list, resumed by hand, or aria2 closed (#13, #15).
- One module per site in `sites/`, and tests with a real aria2 against a fake MEGA, on Windows and Linux (#7).
