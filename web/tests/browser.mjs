// Requires an empty loopback app, the built sample and a Chromium installation.
// Creates a disposable owner. It refuses populated and provider-enabled instances.
import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { execFileSync } from 'node:child_process';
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

async function dailyEcho(page) {
  // This empty installation has no sources to send and no background schedule.
  const settings = async () => (await page.request.get(origin + '/api/echo/settings')).json();
  const menu = page.locator('#workspace-sidebar').getByRole('button', { name: 'Daily Echo' });
  await menu.click();
  const actions = page.locator('.echo-review-actions');
  const configure = actions.getByRole('button', { name: 'Set up text generation' });
  await configure.waitFor();
  assert.equal(new URL(page.url()).hash, '#echo');
  await page.reload();
  await actions.getByRole('button', { name: 'Echo settings' }).click();
  const schedule = page.locator('.echo-ios-switch').first();
  await schedule.waitFor();
  assert(await schedule.isDisabled());
  await page.locator('.echo-settings-save').click();
  await page.locator('.echo-settings-panel').waitFor({ state: 'hidden' });
  await actions.getByRole('button', { name: 'Echo settings' }).click();
  await page.locator('.echo-settings-save').waitFor();
  await page.keyboard.press('Escape');

  await configure.click();
  const form = page.locator('.provider-body form');
  const key = randomBytes(18).toString('hex');
  await form.locator('input[type=url]').fill('https://text.example.invalid/v1');
  await form.getByLabel('Model name', { exact: true }).fill('test-model');
  await form.locator('input[type=password]').fill(key);
  const mutation = (method) =>
    page.waitForResponse(
      (r) => r.url().endsWith('/api/settings/providers/text') && r.request().method() === method,
    );
  const saved = mutation('PUT');
  await form.locator('button[type=submit]').click();
  const response = await saved;
  assert(response.ok());
  assert(!(await response.text()).includes(key));
  assert.equal((await response.json()).capabilities.echo, true);
  const closeProviders = () => page.locator('.providers-sheet header > button').last().click();
  await closeProviders();
  const review = actions.getByRole('button', { name: 'Review yesterday' });
  await review.click();
  const confirm = page.getByRole('alertdialog');
  await confirm.getByRole('button', { name: 'Cancel' }).click();
  assert.equal(new URL(page.url()).hash, '#echo');
  await review.click();
  const submitted = page.waitForResponse((r) => r.url().endsWith('/api/echo/yesterday'));
  await confirm.getByRole('button', { name: 'Review yesterday' }).click();
  const result = await submitted;
  assert(result.ok());
  const { id } = await result.json();
  await page.waitForURL(origin + '/#echo/' + id);
  await page
    .getByText('No material is available for this day.', { exact: true })
    .waitFor({ timeout: 25000 });
  await page.locator(`[data-echo-date="${id}"]`).getByText('No sources', { exact: true }).waitFor();
  assert.equal((await settings()).enabled, false);
  assert.equal((await settings()).tracking_enabled, false);

  await page.locator('#workspace-sidebar .account-profile').click();
  await page
    .locator('.settings-group button')
    .filter({ hasText: 'Model providers' })
    .first()
    .click();
  await page.locator('.provider-list button').first().click();
  await form.locator('.provider-clear').click();
  const cleared = mutation('DELETE');
  await form.locator('.provider-remove button').last().click();
  assert.equal((await (await cleared).json()).capabilities.echo, false);
  await closeProviders();
  await configure.waitFor();
  await page.reload();
  await page.getByText('No material is available for this day.', { exact: true }).waitFor();
  assert.equal(new URL(page.url()).hash, '#echo/' + id);
  await page.setViewportSize({ width: 320, height: 720 });
  await page.goto(origin);
  await page.evaluate(() => localStorage.setItem('glean.language', 'zh'));
  await page.reload();
  await page.getByRole('button', { name: '每日回响', exact: true }).click();
  await actions.getByText('配置文本模型', { exact: true }).waitFor();
  assert(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
  await page.evaluate(() => localStorage.setItem('glean.language', 'en'));
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(origin);
  await page.reload();
  console.log('OK · Daily Echo without a key, manual review, key removal and mobile entry');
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
  await dailyEcho(page);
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

// Test playback with a tiny generated WebM. The release MP4s are deliberately
// outside Git, and unbranded Chromium builds may have no H.264 decoder.
const syntheticVideo = execFileSync('ffmpeg', [
  '-v',
  'error',
  '-nostdin',
  '-f',
  'lavfi',
  '-i',
  'color=c=navy:s=144x96:r=5:d=8',
  '-c:v',
  'libvpx',
  '-f',
  'webm',
  'pipe:1',
]);

async function showcase(locale, mobile) {
  const page = await newPage(locale, mobile);
  const assets = [
    'index.html',
    'zh.html',
    'copy.mjs',
    'tokens.css',
    'sample.js',
    'sample.css',
    'sample.json',
    'squirrel.svg',
    'social.png',
    'release.mp3',
    'daily-echo-en.png',
    'daily-echo-zh.png',
    'mobile-echo-en.png',
    'mobile-echo-zh.png',
    'desktop-en.png',
    'desktop-zh.png',
  ];
  const requested = [];
  // Exercise both a static file server and a host that advertises byte ranges.
  await page.route(origin + '/Glean/**', (route) => {
    const path = new URL(route.request().url()).pathname.slice('/Glean/'.length) || 'index.html';
    if (/^Glean-(tour|daily-echo|daily-echo-mobile)-(en|zh-CN)\.mp4$/.test(path)) {
      requested.push(path);
      return route.fulfill({ contentType: 'video/webm', body: syntheticVideo });
    }
    if (/^Glean-(tour|daily-echo)-(en|zh-CN)\.vtt$/.test(path)) {
      return route.fulfill({
        contentType: 'text/vtt',
        body: 'WEBVTT\n\n00:00:00.000 --> 00:00:08.000\n' + path + '\n',
      });
    }
    if (!assets.includes(path)) return route.fulfill({ status: 404 });
    return route.fulfill({
      path: fileURLToPath(new URL('../../site-build/' + path, import.meta.url)),
      headers: path === 'release.mp3' && mobile ? { 'Accept-Ranges': 'bytes' } : {},
    });
  });
  await page.goto(origin + '/Glean/' + (mobile ? 'zh.html' : ''));
  const shareImage = await page.locator('meta[property="og:image"]').getAttribute('content');
  assert.equal(
    shareImage,
    'https://bearea.github.io/Glean/echo-share-' + (mobile ? 'zh' : 'en') + '.png',
  );
  await page.locator('.agent-example summary').click();
  const answer = page.locator('#agent-result');
  assert(!(await answer.innerText()).includes('20'));
  await page.locator('#agent-email').check();
  assert((await answer.innerText()).includes('20'));
  assert(
    (await page.locator('#agents-guide').getAttribute('href')).endsWith(
      mobile ? 'agents.zh-CN.md' : 'agents.md',
    ),
  );
  await page.locator('#quote').click();
  await mediaAt(page.locator('#recording'), 10.93, 14.77);
  await page.locator('#quote').click();
  assert(await page.locator('#recording').evaluate((a) => a.paused));
  const button = page.locator('#matches button').first();
  await button.waitFor();
  assert.equal(await page.locator('#query').inputValue(), mobile ? '断网' : 'offline');
  assert.equal(await page.locator('#transcript button').count(), 5);
  assert(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
  await button.click();
  const player = page.locator('#recording');
  await mediaAt(player, 6.35, 10.44);
  await page.waitForFunction(() => {
    const a = document.querySelector('#recording');
    return a.paused && !a.seeking;
  });
  assert(Math.abs((await player.evaluate((a) => a.currentTime)) - 10.44) < 0.1);
  await page.locator('#language').click();
  await page.locator('#query').fill('Maya');
  await page.locator('#query').press('Enter');
  await mediaAt(player, 10.93, 14.77);
  await page.locator('#play').click();
  await page.locator('#query').fill('missing-word');
  assert.equal(await page.locator('#matches button').count(), 0);
  assert.deepEqual(requested, []);
  const lang = mobile ? 'zh' : 'en';
  const suffix = mobile ? 'zh-CN' : 'en';
  await page.goto(origin + '/Glean/?tour=echo&lang=' + lang);
  const video = page.locator('#movie');
  await page.locator('#movie-play').click();
  await mediaAt(video, 0.05, 5);
  const echoMovie = (phone) => 'Glean-daily-echo-' + (phone ? 'mobile-' : '') + suffix + '.mp4';
  assert.deepEqual(requested, [echoMovie(mobile)]);
  assert.equal(await video.evaluate((v) => v.src.startsWith('blob:')), !mobile);
  const caption = page.locator('#movie-line');
  await page.waitForFunction(() =>
    document.querySelector('#movie-line').textContent.endsWith('.vtt'),
  );
  assert.equal(await caption.isVisible(), mobile);
  await page.locator('#movie-layout').click();
  await mediaAt(video, 0.05, 6);
  assert.equal(requested.at(-1), echoMovie(!mobile));
  await page.waitForFunction(() =>
    document.querySelector('#movie-line').textContent.endsWith('.vtt'),
  );
  // The phone version always puts the captions below the browser controls.
  assert(await caption.isVisible());
  const captionBox = await caption.boundingBox();
  const movieBox = await video.boundingBox();
  assert(captionBox.y >= movieBox.y + movieBox.height - 1);
  assert.equal(new URL(page.url()).searchParams.get('view'), mobile ? 'desktop' : 'phone');
  assert.equal(
    await page.locator('#movie-captions').getAttribute('href'),
    'Glean-daily-echo-' + suffix + '.vtt',
  );
  await page.locator('#movie-next').click();
  assert(await page.locator('#movie-layout').isHidden());
  await mediaAt(video, 0.05, 5);
  assert.equal(requested.at(-1), 'Glean-tour-' + suffix + '.mp4');
  await page.locator('#movie-lang').click();
  await mediaAt(video, 0.05, 6);
  assert.equal(requested.at(-1), 'Glean-tour-' + (mobile ? 'en' : 'zh-CN') + '.mp4');
  await page.keyboard.press('Escape');
  await page.waitForFunction(() => !location.search.includes('tour'));
  assert.equal(await video.getAttribute('src'), null);
  await page.close();
  console.log('OK · playable sample and both films in ' + locale);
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
