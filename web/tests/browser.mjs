// Requires an empty loopback app, the built sample and a Chromium installation.
// Creates a disposable owner. It refuses populated and provider-enabled instances.
import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';
import { chromium } from 'playwright';

const [, , option, origin] = process.argv;
assert.equal(option, '--disposable-origin');
assert.match(origin, /^http:\/\/127\.0\.0\.1:[1-9]\d{1,4}$/);
const setup = await fetch(origin + '/api/setup', { redirect: 'error' }).then((r) => r.json());
assert.equal(setup.first_run, true, 'Use an empty test installation');
assert(
  !Object.entries(setup).some(([k, v]) => k !== 'first_run' && v),
  'Disable providers for browser tests',
);

const browser = await chromium.launch({ channel: process.env.CHROME_CHANNEL || undefined });
const errors = [];
const external = new Set();
async function newPage(locale, mobile) {
  const page = await browser.newPage({
    locale,
    timezoneId: 'Europe/Paris',
    viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 900 },
    colorScheme: mobile ? 'dark' : 'light',
    isMobile: mobile,
    hasTouch: mobile,
  });
  page.setDefaultTimeout(12000);
  page.on('pageerror', (error) => errors.push(error.name));
  await page.route('**/*', (route) => {
    const url = new URL(route.request().url());
    if (url.origin === origin || url.protocol === 'data:') return route.continue();
    external.add(url.hostname);
    return route.abort();
  });
  return page;
}

async function mediaAt(player, low, high) {
  await player.evaluate(
    async (a, [low, high]) => {
      const start = performance.now();
      while (performance.now() - start < 7000) {
        if (!a.paused && a.currentTime > low && a.currentTime < high) return;
        await new Promise((resolve) => setTimeout(resolve, 50));
      }
      throw Error('Unexpected playback position ' + a.currentTime);
    },
    [low, high],
  );
}

async function library() {
  const page = await newPage('zh-CN', false);
  await page.goto(origin);
  await page.getByRole('button', { name: 'English', exact: true }).click();
  await page.getByRole('button', { name: '简体中文', exact: true }).waitFor();
  assert.equal(await page.locator('html').getAttribute('lang'), 'en-US');
  const zone = page.getByRole('combobox', { name: 'Library time zone' });
  assert.equal(await zone.evaluate((element) => element.value), 'Europe/Paris');
  await zone.selectOption('America/New_York');
  await page.locator('#username').fill('reader');
  const secret = randomBytes(18).toString('hex') + 'A9';
  const inputs = page.locator('input[type=password]');
  assert.equal(await inputs.count(), 2);
  for (const input of await inputs.all()) await input.fill(secret);
  await page.locator('.login-submit').click();
  await page.getByText('Load sample recording', { exact: true }).click();
  await page.locator('.ai-toolbar').click();
  await page.getByRole('tab', { name: 'Search', exact: true }).click();
  const field = page.locator('textarea').last();
  await field.fill('offline');
  await page.getByRole('button', { name: 'Send question' }).last().click();
  await page.locator('.citation-play').first().click();
  const player = page.locator('.citation-player audio').first();
  await mediaAt(player, 6.35, 10.44);
  await page.locator('.citation-open').first().click();
  await page.getByText('Open full source', { exact: true }).first().waitFor();

  await page.goto(origin);
  await page.locator('#workspace-sidebar .account-profile').click();
  await page.getByText('America/New_York', { exact: true }).waitFor();
  await page
    .locator('.settings-group button')
    .filter({ hasText: 'Model providers' })
    .first()
    .click();
  const rows = page.locator('.provider-list button');
  await rows.first().waitFor();
  assert.equal(await rows.count(), 5);
  await rows.nth(2).click();
  const form = page.locator('.provider-body form');
  const dummy = randomBytes(20).toString('hex');
  await form.locator('input[type=url]').fill('https://speech.example.invalid/v1');
  await form.locator('input[type=password]').fill(dummy);
  const saved = page.waitForResponse(
    (r) => r.url().endsWith('/api/settings/providers/file') && r.request().method() === 'PUT',
  );
  await form.locator('button[type=submit]').click();
  const response = await saved;
  assert(response.ok());
  assert(!(await response.text()).includes(dummy));
  await rows.nth(2).click();
  const key = form.locator('input[type=password]');
  assert.equal(await key.inputValue(), '');
  await form.locator('input[type=url]').fill('https://other.example.invalid/v1');
  assert.equal(await key.evaluate((input) => input.required), true);
  await form.locator('.provider-clear').click();
  const cleared = page.waitForResponse(
    (r) => r.url().endsWith('/api/settings/providers/file') && r.request().method() === 'DELETE',
  );
  await form.locator('.provider-remove button').last().click();
  const removal = await cleared;
  assert(removal.ok());
  assert.equal((await removal.json()).slots.file.configured, false);
  await page.close();
  console.log('OK · setup, language switch, source audio, provider setup and removal');
}

async function showcase(locale, mobile) {
  const page = await newPage(locale, mobile);
  const assets = [
    'index.html',
    'tokens.css',
    'sample.js',
    'sample.css',
    'sample.json',
    'squirrel.svg',
    'social.png',
    'release.mp3',
  ];
  // Emulate a GitHub project subdirectory on a static server without range support.
  await page.route(origin + '/Glean/**', (route) => {
    const path = new URL(route.request().url()).pathname.slice('/Glean/'.length) || 'index.html';
    if (!assets.includes(path)) return route.fulfill({ status: 404 });
    return route.fulfill({
      path: fileURLToPath(new URL('../../site-build/' + path, import.meta.url)),
    });
  });
  await page.goto(origin + '/Glean/');
  const shareImage = await page.locator('meta[property="og:image"]').getAttribute('content');
  assert.equal(shareImage, 'https://bearea.github.io/Glean/social.png');
  const button = page.locator('#matches button').first();
  await button.waitFor();
  assert.equal(await page.locator('#query').inputValue(), mobile ? '断网' : 'offline');
  assert.equal(await page.locator('#transcript button').count(), 5);
  assert(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
  await button.click();
  const player = page.locator('#recording');
  await mediaAt(player, 6.35, 10.44);
  await page.waitForFunction(() => document.querySelector('#recording').paused);
  assert(Math.abs((await player.evaluate((a) => a.currentTime)) - 10.44) < 0.1);
  await page.locator('#language').click();
  await page.locator('#query').fill('Maya');
  await page.locator('#query').press('Enter');
  await mediaAt(player, 10.93, 14.77);
  await page.locator('#play').click();
  await page.locator('#query').fill('missing-word');
  assert.equal(await page.locator('#matches button').count(), 0);
  await page.close();
  console.log('OK · playable sample in ' + locale);
}

try {
  await library();
  await Promise.all([showcase('en-US', false), showcase('zh-CN', true)]);
  await delay(0);
  assert.deepEqual(errors, []);
  assert.deepEqual([...external], []);
} finally {
  await browser.close();
}
