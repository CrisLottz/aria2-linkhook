# The demo video

`serve.py` starts a fake web with invented files, two aria2 of their own (one without the hook, one with it) and [AriaNg](https://github.com/mayswind/AriaNg). Everything stays in a temporary folder and nothing touches your aria2.

To record it again:

1. Download AriaNg's AllInOne release and set `ARIANG` to its folder.
2. With [app-walkthrough-skill](https://github.com/CrisLottz/app-walkthrough-skill): `python walkthrough.py take docs/demo --lang en`.

`scenes.en.js` has the narration and the actions, and `walkthrough.config.js` the voice and colours.
