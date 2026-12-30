// The demo's script. Everything on screen is real: AriaNg, aria2 and the hook; only the web and its files are invented.
const fs = require('fs');
const path = require('path');

const PORTS = { without: 16801, with: 16802 };
const PAGE = 'http://archive.org/details/telescope-data/telescope-data.zip';
const mega = () => fs.readFileSync(path.join(__dirname, 'mega_link.txt'), 'utf8');

const rpc = async (who, method, ...params) => {
  const body = JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'aria2.' + method, params });
  return (await (await fetch(`http://127.0.0.1:${PORTS[who]}/jsonrpc`, { method: 'POST', body })).json()).result;
};
const until = async (h, check) => { for (let i = 0; i < 150 && !(await check()); i++) await h.wait(100); };
const menu = (h, route) => h.page.locator(`.main-sidebar a[href="#!/${route}"]`);
const row = (h) => h.page.locator('.task-table-body .row').first();
const folder = (h, who) => h.page.goto('http://127.0.0.1:16800/folder/' + who);
const saved = (h, who, name) => until(h, async () =>
  (await (await fetch('http://127.0.0.1:16800/folder/' + who)).text()).includes(`<td>${name}</td>`));

async function download(h, link) {
  await h.click(h.page.locator('a[href="#!/new"]').first());
  await h.wait(300);
  await h.set(h.page.getByRole('textbox', { name: 'Support multiple URLs' }), link);
  await h.click(h.page.getByRole('button', { name: 'Download Now' }));
  await h.wait(600);
}

module.exports = [
  {
    id: 'b01', start: true,
    say: 'Aria two is a free download engine. It splits a file into many connections, and picks up where it stopped.',
    text: 'aria2 is a free download engine. It splits a file into many connections, and picks up where it stopped.',
    act: async (h) => {
      await h.login('without', 'downloading');
      await h.card({ kicker: 'ARIA2-LINKHOOK', title: 'Paste a link, get the real file', sub: 'A hook for aria2' }, true);
    },
  },
  {
    id: 'b02',
    say: 'This is Aria N G, one of the windows you can use with it. Give it the direct link to a file, and it downloads at full speed.',
    text: 'This is AriaNg, one of the windows you can use with it. Give it the direct link to a file, and it downloads at full speed.',
    act: async (h) => {
      await h.uncard();
      await download(h, 'http://files.example.com/sky-survey.iso');
      await h.spot(row(h), 1500);
    },
  },
  {
    id: 'b03',
    say: 'Here you can see sixteen connections, each one filling its own part of the file, all at the same time.',
    act: async (h) => {
      const [task] = await rpc('without', 'tellActive', ['gid']);
      if (task) await h.go('task/detail/' + task.gid);
      await h.wait(300);
      await h.click(h.page.getByText('Pieces', { exact: true }).first());
    },
  },
  {
    id: 'b04',
    say: 'But most links are not files. They open a download page, like this one from the Internet Archive.',
    act: async (h) => { await download(h, PAGE); },
  },
  {
    id: 'b05',
    say: 'So aria two saves the page. That zip is only a hundred and eighty-six kilobytes, because it is not a zip.',
    text: 'So aria2 saves the page. That zip is only 186 KB, because it is not a zip.',
    act: async (h) => {
      await saved(h, 'without', 'telescope-data.zip');
      await folder(h, 'without');
      await h.wait(1200);
      await h.spot(h.page.getByRole('row', { name: /telescope-data/ }), 3000);
    },
  },
  {
    id: 'b06',
    say: 'Now, the same link with the hook.',
    act: async (h) => {
      await h.card({ kicker: 'SAME ARIA2, SAME LINK', title: 'With the hook', sub: 'Two lines in the configuration' });
      await h.login('with', 'downloading');
    },
  },
  {
    id: 'b07',
    say: 'The hook sees that a page arrived, asks the site for the real file, and puts it in the same list. The page goes away, and the download starts by itself.',
    act: async (h) => {
      await h.uncard();
      await download(h, PAGE);
      await until(h, async () => (await rpc('with', 'tellActive', ['totalLength'])).some((t) => t.totalLength > 1e8));
      await h.wait(700);
      await h.spot(row(h), 1500);
    },
  },
  {
    id: 'b08',
    say: 'This one is a hundred and eighty megabytes. When it ends, the hook checks it against the hash that the site publishes, and only then saves it with its real name.',
    text: 'This one is 180 MB. When it ends, the hook checks it against the hash that the site publishes, and only then saves it with its real name.',
    act: async (h) => {
      await h.spot(row(h), 3000);
      await saved(h, 'with', 'telescope-data.zip');
      await folder(h, 'with');
      await h.wait(300);
      await h.spot(h.page.getByRole('row', { name: /telescope-data/ }), 2500);
    },
  },
  {
    id: 'b09',
    say: 'Files from MEGA are also decrypted. And when its free quota runs out, the hook does not go around it.',
    act: async (h) => {
      await h.go('downloading');
      await h.wait(500);
      await download(h, mega());
    },
  },
  {
    id: 'b10',
    say: 'The download stays paused, its name says when the next try is, and it goes on by itself.',
    act: async (h) => {
      await until(h, async () => (await rpc('with', 'tellWaiting', 0, 5, ['gid'])).length);
      await h.click(menu(h, 'waiting'));
      await h.wait(900);
      await h.spot(row(h), 2600);
    },
  },
  {
    id: 'b11',
    say: 'When the time comes, it asks for a new address and continues from the same point, until the file is complete and decrypted.',
    act: async (h) => {
      await saved(h, 'with', 'field-recordings.7z');
      await folder(h, 'with');
      await h.spot(h.page.getByRole('row', { name: /field-recordings/ }), 1800);
    },
  },
  {
    id: 'b12', tail: 1500,
    say: 'It works with MEGA, the Internet Archive, Hugging Face, Dropbox and GitHub, and it is free and open source.',
    act: async (h) => {
      await h.card({ kicker: 'FREE AND OPEN SOURCE', title: 'aria2-linkhook', sub: 'github.com/CrisLottz/aria2-linkhook' });
    },
  },
];
