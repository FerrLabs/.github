import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, test } from 'node:test';
import { fileURLToPath } from 'node:url';

const CHECK = fileURLToPath(new URL('./check.mjs', import.meta.url));
const COPY = {
  en: { path: '/', title: 'Home', body: 'Welcome', other: 'fr' },
  fr: { path: '/fr/', title: 'Accueil', body: 'Bienvenue', other: 'en' },
};
const ALTERNATES = [
  '<link rel="alternate" hreflang="en" href="https://example.com/">',
  '<link rel="alternate" hreflang="fr" href="https://example.com/fr/">',
].join('');
const roots = [];

after(() => Promise.all(roots.map((root) => rm(root, { recursive: true, force: true }))));

function page(lang, { inPlace, updatesTitle, translated }) {
  const alternates = translated ? ALTERNATES : '';
  return `<!doctype html>
<html lang="${lang}">
<head><meta charset="utf-8"><link rel="icon" href="data:,">${alternates}<title>${COPY[lang].title}</title></head>
<body>
<flr-site-locale-picker><button type="button">Language</button></flr-site-locale-picker>
<main>${COPY[lang].body}</main>
<div class="cdk-overlay-container"></div>
<script>
const copy = ${JSON.stringify(COPY)};
const overlay = document.querySelector('.cdk-overlay-container');
function render(lang) {
  document.documentElement.lang = lang;
  ${updatesTitle ? 'document.title = copy[lang].title;' : ''}
  document.querySelector('main').textContent = copy[lang].body;
  overlay.replaceChildren();
}
document.querySelector('button').addEventListener('click', () => {
  const target = copy[document.documentElement.lang].other;
  const link = document.createElement('a');
  link.hreflang = target;
  link.href = copy[target].path;
  link.textContent = target;
  if (${inPlace}) link.addEventListener('click', (event) => {
    event.preventDefault();
    history.pushState(null, '', link.href);
    render(target);
  });
  overlay.replaceChildren(link);
});
addEventListener('popstate', () => render(location.pathname === '/fr/' ? 'fr' : 'en'));
</script>
</body>
</html>`;
}

async function check(options) {
  const settings = { inPlace: true, updatesTitle: true, translated: true, ...options };
  const root = await mkdtemp(join(tmpdir(), 'locale-parity-'));
  roots.push(root);
  await mkdir(join(root, 'fr'));
  await writeFile(join(root, 'index.html'), page('en', settings));
  await writeFile(join(root, 'fr', 'index.html'), page('fr', settings));
  return new Promise((done) => {
    execFile(process.execPath, [CHECK, root], { timeout: 120_000 }, (error, stdout, stderr) => {
      done({ code: error ? error.code : 0, output: stdout + stderr });
    });
  });
}

test('passes when the switch happens in place and survives Back', async () => {
  const { code, output } = await check();
  assert.equal(code, 0, output);
  assert.match(output, /OK - 2 switches/);
});

test('fails when the switch loads a new document', async () => {
  const { code, output } = await check({ inPlace: false });
  assert.equal(code, 1, output);
  assert.match(output, /the switch loaded a new document/);
});

test('fails when the switched page differs from a fresh load', async () => {
  const { code, output } = await check({ updatesTitle: false });
  assert.equal(code, 1, output);
  assert.match(output, /title: missing/);
});

test('fails when no page declares a translation', async () => {
  const { code, output } = await check({ translated: false });
  assert.equal(code, 1, output);
  assert.match(output, /no page with a prerendered translation/);
});
