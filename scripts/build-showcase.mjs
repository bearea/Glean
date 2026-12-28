// Export only the fictional recording, viewer, selected documentation images and films.
import { copy } from '../showcase/copy.mjs';
import { createHash } from 'node:crypto';
import { join } from 'node:path';
import { execFileSync } from 'node:child_process';
import { copyFile, mkdir, readFile, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import assert from 'node:assert/strict';

const root = new URL('../', import.meta.url);
const output = new URL('site-build/', root);
const sample = new URL('web/public/examples/', root);
const sound = new URL('release.mp3', sample);
const captions = new URL('release.vtt', sample);
const text = await readFile(captions, 'utf8');

function seconds(value) {
  const [h, m, s] = value.split(':').map(Number);
  return h * 3600 + m * 60 + s;
}

// The sample has exactly two lines per cue. The app uses its own full importer.
const cues = text
  .trim()
  .split(/\r?\n\r?\n/)
  .slice(1)
  .map((block) => {
    const [range, en, zh, ...extra] = block.split(/\r?\n/);
    const [start, end] = range.split(' --> ').map(seconds);
    assert(en && zh && !extra.length && start >= 0 && end > start, 'Invalid sample cue');
    return { start, end, en, zh };
  });

const rate = 16000;
const pcm = execFileSync(
  'ffmpeg',
  [
    '-nostdin',
    '-loglevel',
    'error',
    '-i',
    fileURLToPath(sound),
    '-ac',
    '1',
    '-ar',
    String(rate),
    '-f',
    's16le',
    'pipe:1',
  ],
  { maxBuffer: 4 * 1024 * 1024 },
);
const frames = pcm.length / 2;
const duration = frames / rate;
assert(cues.length > 0 && cues.at(-1).end <= duration);
assert(cues.every((cue, i) => i === 0 || cue.start >= cues[i - 1].end));

// Use the peak level of each interval, with a square-root scale for quiet syllables.
const peaks = Array.from({ length: 100 }, (_, i) => {
  let peak = 0;
  for (let j = Math.floor((i * frames) / 100); j < Math.floor(((i + 1) * frames) / 100); j++) {
    peak = Math.max(peak, Math.abs(pcm.readInt16LE(j * 2)));
  }
  return Math.round(32 * Math.sqrt(peak / 32768));
});

await mkdir(output, { recursive: true });
const base = 'https://bearea.github.io/Glean/';
const template = await readFile(new URL('showcase/index.html', root), 'utf8');
const quote = cues.find((cue) => cue.en.includes('Maya'));
assert(quote);
const firstBar = Math.floor((quote.start / duration) * peaks.length);
const lastBar = Math.ceil((quote.end / duration) * peaks.length);
const wave = peaks
  .slice(firstBar, lastBar)
  .map((peak, i, array) => {
    const x = ((i + 0.5) * 200) / array.length;
    const h = Math.max(2, peak * 0.58);
    return `<path d="M${x} ${20 - h}v${h * 2}"/>`;
  })
  .join('');
for (const [lang, file] of [
  ['en', 'index.html'],
  ['zh', 'zh.html'],
]) {
  const zh = lang === 'zh',
    c = copy[lang],
    url = zh ? base + file : base;
  const schema = JSON.stringify({
    '@context': 'https://schema.org',
    '@type': 'SoftwareSourceCode',
    name: 'Glean',
    alternateName: '拾臻',
    description: c.description,
    url,
    codeRepository: 'https://github.com/bearea/Glean',
    license: 'https://github.com/bearea/Glean/blob/main/LICENSE',
    inLanguage: zh ? 'zh-CN' : 'en',
  });
  const fields = {
    ...c,
    url,
    locale: zh ? 'zh_CN' : 'en_US',
    social: zh ? 'echo-share-zh.png' : 'echo-share-en.png',
    schema,
    wave,
  };
  let html = template
    .replace(/\{\{(\w+)\}\}/g, (_, key) => {
      assert(fields[key], key);
      return fields[key];
    })
    .replace(/(data-copy="(\w+)"[^>]*>)[^<]*/g, (_, open, key) => {
      assert(c[key], key);
      return open + c[key].replaceAll('&', '&amp;').replaceAll('<', '&lt;');
    });
  if (zh)
    html = html
      .replace('<html lang="en">', '<html lang="zh-CN">')
      .replace(
        'href="zh.html" lang="zh-CN" id="language">简体中文',
        'href="./" lang="en" id="language">English',
      )
      .replace('href="daily-echo.html"', 'href="daily-echo-zh.html"')
      .replaceAll('lang=en', 'lang=zh')
      .replaceAll('Glean#quick-start', 'Glean/blob/main/README.zh-CN.md#快速开始')
      .replace('docs/agents.md', 'docs/agents.zh-CN.md')
      .replace('providers.md#daily-echo', 'providers.zh-CN.md#每日回响')
      .replaceAll('Search the transcript', c.search)
      .replace('Loading the sample…', c.loading)
      .replace('Enable JavaScript to search this clip.', '启用 JavaScript 即可搜索录音。');
  assert(html.includes(c.watch) && html.includes(c.hero) && !html.includes('{{'));
  await writeFile(new URL(file, output), html);
}
// Publish the short source excerpt separately so reading the article never loads a film.
execFileSync('ffmpeg', [
  '-nostdin',
  '-loglevel',
  'error',
  '-y',
  '-ss',
  String(quote.start),
  '-t',
  String(quote.end - quote.start),
  '-i',
  fileURLToPath(sound),
  '-map_metadata',
  '-1',
  '-b:a',
  '64k',
  fileURLToPath(new URL('promise.mp3', output)),
]);
const storyTemplate = await readFile(new URL('showcase/story.html', root), 'utf8');
const storyFiles = ['daily-echo.html', 'daily-echo-zh.html'];
const published = '2026-12-28T12:36:58+08:00';
for (const [index, file] of storyFiles.entries()) {
  const zh = index === 1;
  const lang = zh ? 'zh' : 'en';
  const article = await readFile(new URL(`showcase/story-${lang}.html`, root), 'utf8');
  const title = article
    .replaceAll(/<\/?span>/g, '')
    .match(/<h1>([\s\S]*?)<\/h1>/)?.[1]
    .trim()
    .replace(/\s+/g, ' ');
  const fields = {
    article,
    title,
    published,
    image: `${base}echo-share-${lang}.png`,
    locale: zh ? 'zh_CN' : 'en_US',
    base,
    lang,
    url: base + file,
    language: zh ? 'zh-CN' : 'en',
    home: zh ? 'zh.html' : './',
    other: storyFiles[1 - index],
    demo: copy[lang].demoLabel,
    alternate: zh ? 'en' : 'zh-CN',
    switcher: zh ? 'English' : '简体中文',
    date: zh ? '2026 年 12 月 28 日' : 'December 28, 2026',
    summary: zh
      ? '周日说好再测一次，周一有了结果。看看 Glean 如何把原话和测试记录放在一起。'
      : 'A Sunday voice note and a Monday test log. How Glean keeps a decision, its outcome and the original recording together.',
  };
  fields.schema = JSON.stringify({
    '@context': 'https://schema.org',
    '@type': 'BlogPosting',
    headline: title,
    description: fields.summary,
    mainEntityOfPage: fields.url,
    image: fields.image,
    inLanguage: fields.language,
    datePublished: published,
    author: { '@type': 'Person', name: 'bearea', url: 'https://github.com/bearea' },
  }).replaceAll('<', '\\u003c');
  const page = storyTemplate.replace(/{{(\w+)}}/g, (_, key) => {
    assert(fields[key], key);
    return fields[key];
  });
  assert(!page.includes('{{') && !page.includes('.mp4'));
  await writeFile(new URL(file, output), page);
}
await writeFile(
  new URL('sitemap.xml', output),
  `<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">${['', 'zh.html', ...storyFiles].map((file) => `<url><loc>${base}${file}</loc></url>`).join('')}</urlset>`,
);
for (const name of ['copy.mjs', 'sample.css', 'sample.js', 'story.css']) {
  await copyFile(new URL('showcase/' + name, root), new URL(name, output));
}
await copyFile(new URL('web/src/tokens.css', root), new URL('tokens.css', output));
await copyFile(
  new URL('web/public/brand-shizhen-squirrel-themed.svg', root),
  new URL('squirrel.svg', output),
);
// GitHub can cache these Pages images through its image proxy.
// Keep this list explicit so an unrelated file in docs/assets never goes live by accident.
const images = ['social.png', 'sample.png', 'echo-share-en.png', 'echo-share-zh.png'];
for (const lang of ['en', 'zh']) {
  images.push(
    `search-${lang}.gif`,
    `echo-${lang}.gif`,
    `replay-${lang}.gif`,
    `phones-${lang}.webp`,
  );
  for (const view of [
    'desktop',
    'daily-echo',
    'mobile',
    'mobile-library',
    'mobile-echo',
    'mobile-overview',
    'providers',
  ]) {
    images.push(`${view}-${lang}.png`);
  }
}
for (const name of images) {
  await copyFile(new URL('docs/assets/' + name, root), new URL(name, output));
}
await copyFile(captions, new URL('release.vtt', output));
await copyFile(sound, new URL('release.mp3', output));
await writeFile(new URL('sample.json', output), JSON.stringify({ cues, duration, peaks }));

// A typo in a Pages link should fail the build before it reaches GitHub's image cache.
const media = new Set([
  ...images,
  ...storyFiles,
  'promise.mp3',
  'zh.html',
  'squirrel.svg',
  'release.mp3',
  'release.vtt',
]);
for (const doc of [
  'README.md',
  'README.zh-CN.md',
  'docs/providers.md',
  'docs/providers.zh-CN.md',
]) {
  const markdown = await readFile(new URL(doc, root), 'utf8');
  for (const [, name] of markdown.matchAll(/https:\/\/bearea\.github\.io\/Glean\/([^\s)"?#]+)/g)) {
    assert(media.has(name), `${doc} links to a file missing from Pages: ${name}`);
  }
}

const [option, source] = process.argv.slice(2);
if (option) {
  assert(option === '--tours' && source, 'Expected --tours <release directory>');
  const manifest = await readFile(new URL('showcase/tours.sha256', root), 'utf8');
  const checksums = new Map(
    manifest
      .trim()
      .split(/\r?\n/)
      .map((line) => {
        const [hash, name] = line.split('  ');
        return [name, hash];
      }),
  );
  for (const title of ['tour', 'daily-echo', 'daily-echo-mobile']) {
    for (const language of ['en', 'zh-CN']) {
      // Both layouts share the narration and timing.
      for (const extension of title === 'daily-echo-mobile' ? ['mp4'] : ['mp4', 'vtt']) {
        const name = `Glean-${title}-${language}.${extension}`;
        const data = await readFile(join(source, name));
        assert.equal(
          createHash('sha256').update(data).digest('hex'),
          checksums.get(name),
          'Unexpected release file: ' + name,
        );
        await writeFile(new URL(name, output), data);
      }
    }
  }
}
console.log('Built the Glean sample in site-build/');
