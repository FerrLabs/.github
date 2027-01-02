#!/usr/bin/env node
import { createServer } from 'node:http';
import { readFile, readdir } from 'node:fs/promises';
import { extname, join, relative, resolve, sep } from 'node:path';
import { chromium } from 'playwright';

const ROOT = resolve(process.argv[2]);
const CONCURRENCY = 6;
const SETTLE_TIMEOUT_MS = 10_000;
const POLL_MS = 100;
const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.json': 'application/json',
  '.svg': 'image/svg+xml',
  '.webp': 'image/webp',
  '.woff2': 'font/woff2',
  '.xml': 'application/xml',
};

async function htmlFiles(dir) {
  const entries = await readdir(dir, { withFileTypes: true });
  const nested = await Promise.all(
    entries.map((entry) => {
      const full = join(dir, entry.name);
      if (entry.isDirectory()) return htmlFiles(full);
      return entry.name === 'index.html' ? [full] : [];
    }),
  );
  return nested.flat();
}

function routeOf(file) {
  const dir = relative(ROOT, join(file, '..')).split(sep).join('/');
  return dir ? `/${dir}/` : '/';
}

function attributes(tag) {
  return Object.fromEntries([...tag.matchAll(/([\w:-]+)="([^"]*)"/g)].map((m) => [m[1], m[2]]));
}

function alternatesOf(html) {
  return [...html.matchAll(/<link\b[^>]*>/g)]
    .map((m) => attributes(m[0]))
    .filter((link) => link.rel === 'alternate' && link.hreflang && link.hreflang !== 'x-default')
    .map((link) => ({ lang: link.hreflang, route: new URL(link.href).pathname }));
}

async function languagePairs() {
  const pages = new Map();
  for (const file of await htmlFiles(ROOT)) {
    pages.set(routeOf(file), await readFile(file, 'utf8'));
  }
  const pairs = [];
  for (const [from, html] of pages) {
    const alternates = alternatesOf(html);
    if (!alternates.some((alternate) => alternate.route === from)) continue;
    for (const { lang, route } of alternates) {
      if (route !== from && pages.has(route)) pairs.push({ from, to: route, lang });
    }
  }
  return pairs;
}

async function fileFor(pathname) {
  const path = join(ROOT, decodeURIComponent(pathname));
  if (!path.startsWith(ROOT)) return null;
  for (const candidate of [path, join(path, 'index.html')]) {
    try {
      return { body: await readFile(candidate), type: MIME[extname(candidate)] };
    } catch {
      continue;
    }
  }
  return null;
}

function serve() {
  const server = createServer(async (request, response) => {
    const file = await fileFor(new URL(request.url, 'http://localhost').pathname);
    response.statusCode = file ? 200 : 404;
    response.setHeader('content-type', file?.type ?? 'application/octet-stream');
    response.end(file?.body);
  });
  return new Promise((ready) => server.listen(0, () => ready(server)));
}

function snapshot(page) {
  return page.evaluate(() => {
    const live = [...document.querySelectorAll('[aria-live]')];
    for (const region of live) region.hidden = true;
    const text = document.body.innerText;
    for (const region of live) region.hidden = false;
    const translated = ['aria-label', 'title', 'placeholder', 'alt'];
    return {
      lang: document.documentElement.lang,
      title: document.title,
      head: [
        ...document.head.querySelectorAll(
          'meta[name], meta[property], link[rel=canonical], link[rel=alternate]',
        ),
      ]
        .map((element) => element.outerHTML.replace(/\s_ng[\w-]*(="[^"]*")?/g, ''))
        .sort(),
      text,
      links: [...document.querySelectorAll('a')].map((link) => link.getAttribute('href')),
      attributes: [...document.querySelectorAll(translated.map((name) => `[${name}]`).join(','))]
        .filter((element) => !element.closest('.cdk-overlay-container'))
        .map((element) => translated.map((name) => element.getAttribute(name)).join('|')),
    };
  });
}

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

async function settledSnapshot(page) {
  let previous = JSON.stringify(await snapshot(page));
  for (const deadline = Date.now() + SETTLE_TIMEOUT_MS; Date.now() < deadline;) {
    await sleep(POLL_MS);
    const current = JSON.stringify(await snapshot(page));
    if (current === previous) return JSON.parse(current);
    previous = current;
  }
  return JSON.parse(previous);
}

function differences(expected, actual) {
  return Object.keys(expected)
    .filter((key) => JSON.stringify(expected[key]) !== JSON.stringify(actual[key]))
    .map((key) => {
      const lines = (value) => (typeof value === 'string' ? value.split('\n') : value);
      const want = lines(expected[key]);
      const got = lines(actual[key]);
      const missing = want.filter((line) => !got.includes(line)).slice(0, 3);
      const extra = got.filter((line) => !want.includes(line)).slice(0, 3);
      return `${key}: missing ${JSON.stringify(missing)}, unexpected ${JSON.stringify(extra)}`;
    });
}

async function differencesOnceSettled(page, expected) {
  let found = [];
  for (const deadline = Date.now() + SETTLE_TIMEOUT_MS; Date.now() < deadline;) {
    found = differences(expected, await snapshot(page));
    if (found.length === 0) return found;
    await sleep(POLL_MS);
  }
  return found;
}

function watchErrors(page) {
  const errors = [];
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(`console: ${message.text()}`);
  });
  page.on('pageerror', (error) => errors.push(`exception: ${error.message}`));
  return errors;
}

async function freshLoad(context, url) {
  const page = await context.newPage();
  const errors = watchErrors(page);
  await page.goto(url, { waitUntil: 'networkidle' });
  const result = { snapshot: await settledSnapshot(page), errors };
  await page.close();
  return result;
}

async function isolatedContext(browser, origin) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  await context.route(
    (url) => url.origin !== origin,
    (route) =>
      route.fulfill({
        status: 204,
        headers: { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' },
      }),
  );
  return context;
}

async function checkPair(browser, origin, { from, to, lang }) {
  const context = await isolatedContext(browser, origin);
  const page = await context.newPage();
  const errors = watchErrors(page);
  const failures = [];
  const sameDocument = () => page.evaluate(() => globalThis.__localeParityDocument === true);
  try {
    await page.goto(origin + from, { waitUntil: 'networkidle' });
    await page.evaluate(() => {
      globalThis.__localeParityDocument = true;
    });
    await page.locator('flr-site-locale-picker button').first().click();
    await page.locator(`.cdk-overlay-container a[hreflang="${lang}"]`).click();
    await page.waitForURL(origin + to, { timeout: SETTLE_TIMEOUT_MS });

    const target = await freshLoad(context, origin + to);
    failures.push(...target.errors.map((error) => `fresh load of ${to}: ${error}`));
    if (!(await sameDocument())) throw new Error('the switch loaded a new document');
    failures.push(...(await differencesOnceSettled(page, target.snapshot)));

    await page.goBack();
    await page.waitForURL(origin + from, { timeout: SETTLE_TIMEOUT_MS });
    const source = await freshLoad(context, origin + from);
    if (!(await sameDocument())) failures.push('Back loaded a new document');
    failures.push(
      ...(await differencesOnceSettled(page, source.snapshot)).map((d) => `after Back, ${d}`),
    );
  } catch (error) {
    failures.push(error.message.split('\n')[0]);
  }
  failures.push(...errors);
  await context.close();
  return failures;
}

const pairs = await languagePairs();
if (pairs.length === 0) {
  console.error(`[locale-parity] FAIL - no page with a prerendered translation in ${ROOT}`);
  process.exit(1);
}

const server = await serve();
const origin = `http://localhost:${server.address().port}`;
const browser = await chromium.launch();

const queue = [...pairs];
const failed = [];
await Promise.all(
  Array.from({ length: CONCURRENCY }, async () => {
    for (let pair = queue.shift(); pair; pair = queue.shift()) {
      const failures = await checkPair(browser, origin, pair);
      if (failures.length) failed.push({ pair, failures });
    }
  }),
);

await browser.close();
server.close();

if (failed.length) {
  console.error(`[locale-parity] FAIL - ${failed.length} of ${pairs.length} switches differ:`);
  for (const { pair, failures } of failed) {
    console.error(`  ${pair.from} -> ${pair.to}`);
    for (const failure of failures) console.error(`    - ${failure}`);
  }
  process.exit(1);
}
console.log(
  `[locale-parity] OK - ${pairs.length} switches keep the document, match a fresh load and survive Back`,
);
