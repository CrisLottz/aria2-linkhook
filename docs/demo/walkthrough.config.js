// The demo video, made with https://github.com/CrisLottz/app-walkthrough-skill
// ARIANG is the folder with AriaNg's index.html (the AllInOne release).
const PORTS = { without: 16801, with: 16802 };

module.exports = {
  name: 'aria2_linkhook_demo',
  app: 'http://127.0.0.1:16800/#!/',
  languages: { en: { voice: 'af_heart', speed: 1.0, locale: 'en-US' } },
  safeTop: 0,
  serve: { cmd: `python serve.py "${process.env.ARIANG}"`, cwd: '.', url: 'http://127.0.0.1:16800/' },
  brand: { accent: '#C8372D', card: '#3A2412', kicker: '#E0A868', sub: '#E3CBA2' },
  login: async (h, who, route) => {
    await h.page.goto(`http://127.0.0.1:16800/#!/settings/rpc/set/http/127.0.0.1/${PORTS[who]}/jsonrpc`);
    await h.page.waitForTimeout(800);
    await h.page.goto('http://127.0.0.1:16800/#!/' + route);
    await h.page.waitForTimeout(800);
  },
};
