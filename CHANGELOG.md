# Changelog

One entry per version, newest first. No version is tagged yet: 0.1.0 comes once real downloads are tested from start to finish ([#1](https://github.com/CrisLottz/aria2-linkhook/issues/1)).

## Unreleased

- MEGA file links pasted in any aria2 UI download the real file, which is then decrypted and verified (#7).
- Expired URLs are renewed and the download resumes. When the transfer quota runs out it stays paused and is tried again (#7) when MEGA says it renews, or every hour if it does not say (#10, #11).
- While it waits for the quota, the name in the list says so and when the next try is (#8, #9).
- One module per site in `sites/`, and tests with a real aria2 against a fake MEGA, on Windows and Linux (#7).
