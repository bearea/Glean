// Export only the fictional recording, viewer, selected documentation images and films.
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
for (const name of ['index.html', 'sample.css', 'sample.js']) {
  await copyFile(new URL('showcase/' + name, root), new URL(name, output));
}
await copyFile(new URL('web/src/tokens.css', root), new URL('tokens.css', output));
await copyFile(
  new URL('web/public/brand-shizhen-squirrel-themed.svg', root),
  new URL('squirrel.svg', output),
);
// GitHub can cache these Pages images through its image proxy.
// Keep this list explicit so an unrelated file in docs/assets never goes live by accident.
const images = ['social.png', 'sample.png'];
for (const lang of ['en', 'zh']) {
  images.push(`search-${lang}.gif`);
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
const media = new Set([...images, 'squirrel.svg', 'release.mp3', 'release.vtt']);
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
