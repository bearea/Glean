import { copy } from './copy.mjs';
const byId = (id) => document.getElementById(id);
const audio = byId('recording');
const query = byId('query');
const play = byId('play');
const seek = byId('seek');
const waveform = byId('waveform');
const transcript = byId('transcript');
const matches = byId('matches');
const notice = byId('notice');
const failure = byId('failure');
const language = byId('language');
const locationURL = new URL(location.href);
const tourLinks = document.querySelectorAll('[data-tour]');
const cinema = byId('cinema');
const movie = byId('movie');
let lang = /^zh\b/i.test(locationURL.searchParams.get('lang') || document.documentElement.lang)
  ? 'zh'
  : 'en';
let c = copy[lang];
let track;
let clip;
let frame;
let segmentTimer;
let activeRequest = 0;
let rows = [];
let bars = [];
let chips = [];
let matchButtons = [];
let filtered = [];

function time(t) {
  return '00:' + String(Math.floor(t)).padStart(2, '0');
}
function element(tag, text) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
}
function action(text, handler) {
  const button = element('button', text);
  button.type = 'button';
  button.addEventListener('click', handler);
  return button;
}
function updateEvidence() {
  byId('agent-result').textContent = byId('agent-email').checked ? c.agentAfter : c.agentPending;
}
byId('agent-email').addEventListener('change', updateEvidence);

function localize() {
  const zh = lang === 'zh';
  c = copy[lang];
  document.documentElement.lang = zh ? 'zh-CN' : 'en';
  if (!cinema.open) document.title = c.title;
  for (const node of document.querySelectorAll('[data-copy]'))
    node.textContent = c[node.dataset.copy];
  updateEvidence();
  byId('agents-guide').href =
    'https://github.com/bearea/Glean/blob/main/docs/agents' + (zh ? '.zh-CN.md' : '.md');
  language.textContent = zh ? 'English' : '简体中文';
  byId('guide').href =
    'https://github.com/bearea/Glean/blob/main/docs/providers' +
    (zh ? '.zh-CN.md#每日回响' : '.md#daily-echo');
  byId('start').href =
    'https://github.com/bearea/Glean' +
    (zh ? '/blob/main/README.zh-CN.md#快速开始' : '#quick-start');
  language.href = zh ? './' : 'zh.html';
  language.lang = zh ? 'en' : 'zh-CN';
  byId('install').href =
    'https://github.com/bearea/Glean' +
    (zh ? '/blob/main/README.zh-CN.md#快速开始' : '#quick-start');
  byId('story').href = zh ? 'daily-echo-zh.html' : 'daily-echo.html';
  byId('portrait').href = tourURL('echo', 'phone');
  for (const link of tourLinks) link.href = tourURL(link.dataset.tour);
  byId('movie-close').setAttribute('aria-label', c.close);
  byId('movie-play').setAttribute('aria-label', c.playVideo);
  byId('movie-lang').textContent = language.textContent;
  byId('movie-lang').lang = language.lang;
  query.placeholder = c.search;
  query.setAttribute('aria-label', c.search);
  seek.setAttribute('aria-label', c.seek);
  play.setAttribute('aria-label', c.play);
  notice.textContent = c.loading;
  if (!track) return;
  chips = c.hints.map((value) =>
    action(value, () => {
      query.value = value;
      search();
    }),
  );
  byId('suggestions').replaceChildren(element('span', c.try), ...chips);
  rows = track.cues.map((cue) => {
    const row = action('', () => playClip(cue));
    row.setAttribute('aria-label', [c.clip, time(cue.start), cue[lang]].join(' '));
    row.append(element('time', time(cue.start)), element('span', cue[lang]));
    const li = element('li');
    li.append(row);
    return row;
  });
  transcript.replaceChildren(...rows.map((row) => row.parentElement));
  if (!failure.hidden) failure.textContent = c.retry;
  search();
}

function highlight(node, text, index, length) {
  if (index < 0 || length === 0) {
    node.textContent = text;
    return;
  }
  node.replaceChildren(
    text.slice(0, index),
    element('mark', text.slice(index, index + length)),
    text.slice(index + length),
  );
}
function search() {
  const term = query.value.trim().toLowerCase();
  const other = lang === 'zh' ? 'en' : 'zh';
  filtered = [];
  matchButtons = [];
  matches.replaceChildren();
  chips.forEach((chip) =>
    chip.setAttribute('aria-pressed', String(chip.textContent.toLowerCase() === term)),
  );
  track.cues.forEach((cue, i) => {
    const index = term ? cue[lang].toLowerCase().indexOf(term) : -1;
    const second = term ? cue[other].toLowerCase().indexOf(term) : -1;
    const found = index >= 0 || second >= 0;
    rows[i].classList.toggle('hit', found);
    highlight(rows[i].lastElementChild, cue[lang], index, term.length);
    if (!found) return;
    filtered.push(cue);
    const article = element('article');
    const quote = element('p');
    const target = index >= 0 ? lang : other;
    quote.lang = target;
    highlight(quote, cue[target], index >= 0 ? index : second, term.length);
    const button = action('', () => playClip(cue));
    button.className = 'clip';
    const svg = play.querySelector('svg').cloneNode(true);
    button.append(svg, element('span'), element('time', time(cue.start)));
    matchButtons.push(button);
    article.append(quote, button);
    matches.append(article);
  });
  notice.textContent = !term ? c.empty : filtered.length ? c.result(filtered.length) : c.no;
  bars.forEach((bar, i) => {
    const pos = ((i + 0.5) / bars.length) * track.duration;
    bar.classList.toggle(
      'hit',
      filtered.some((cue) => pos >= cue.start && pos < cue.end),
    );
  });
  update();
}
function update() {
  if (!track) return;
  const pos = audio.currentTime;
  const playing = !audio.paused;
  byId('elapsed').textContent = time(pos);
  seek.value = String(pos);
  seek.setAttribute('aria-valuetext', time(pos));
  const active = playing && clip === track.cues[3];
  byId('quote').setAttribute('aria-pressed', String(active));
  byId('quote-label').textContent = active ? c.pause : c.listen;
  play.classList.toggle('playing', playing);
  play.setAttribute('aria-label', playing ? c.pause : c.play);
  rows.forEach((row, i) => {
    const cue = track.cues[i];
    row.setAttribute('aria-current', String(playing && pos >= cue.start && pos < cue.end));
  });
  matchButtons.forEach((button, i) => {
    const current = playing && filtered[i] === clip;
    button.classList.toggle('playing', current);
    button.querySelector('span').textContent = current ? c.pause : c.playMatch;
  });
  const percent = pos / track.duration;
  bars.forEach((bar, i) => bar.classList.toggle('played', (i + 0.5) / bars.length <= percent));
}
function stop() {
  activeRequest++;
  clearTimeout(segmentTimer);
  audio.pause();
  clip = undefined;
  update();
}
function tick() {
  cancelAnimationFrame(frame);
  if (clip && audio.currentTime >= clip.end) {
    const end = clip.end;
    stop();
    audio.currentTime = end;
    return;
  }
  update();
  if (!audio.paused) frame = requestAnimationFrame(tick);
}
function stopAtBoundary() {
  clearTimeout(segmentTimer);
  if (!clip || audio.paused) return;
  if (audio.currentTime >= clip.end) tick();
  else
    segmentTimer = setTimeout(stopAtBoundary, Math.max(25, 1000 * (clip.end - audio.currentTime)));
}
async function start() {
  const id = ++activeRequest;
  failure.hidden = true;
  try {
    await audio.play();
    if (id !== activeRequest) return;
    tick();
    stopAtBoundary();
  } catch {
    if (id !== activeRequest) return;
    stop();
    failure.hidden = false;
    failure.textContent = c.retry;
  }
}
function playClip(cue) {
  if (clip === cue && !audio.paused) {
    stop();
    return;
  }
  clip = cue;
  audio.currentTime = cue.start;
  void start();
}
play.addEventListener('click', () => {
  if (!audio.paused) {
    stop();
    return;
  }
  clip = undefined;
  if (audio.currentTime >= track.duration - 0.05) audio.currentTime = 0;
  void start();
});
seek.addEventListener('input', () => {
  clip = undefined;
  audio.currentTime = Number(seek.value);
  update();
});
audio.addEventListener('timeupdate', tick);
audio.addEventListener('pause', update);
audio.addEventListener('ended', stop);
query.addEventListener('input', search);
query.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && !event.isComposing && filtered.length) playClip(filtered[0]);
});
// Only the two built-in films are addressable. Deep links wait for a play gesture.
function tourURL(id, view = '') {
  return '?tour=' + id + '&lang=' + lang + (id === 'echo' && view ? '&view=' + view : '');
}
let movieRequest;
function unloadMovie() {
  movieRequest?.abort();
  movieRequest = undefined;
  movie.pause();
  if (movie.src.startsWith('blob:')) URL.revokeObjectURL(movie.src);
  movie.onloadedmetadata = null;
  movie.replaceChildren();
  byId('movie-line').hidden = true;
  byId('movie-line').textContent = '';
  movie.removeAttribute('src');
  movie.load();
}

async function showTour(id, playNow = false, position = 0, view = '') {
  if (id !== 'recording' && id !== 'echo') return;
  stop();
  const echo = id === 'echo';
  const next = echo ? 'recording' : 'echo';
  const name = (echo ? 'Glean-daily-echo-' : 'Glean-tour-') + (lang === 'zh' ? 'zh-CN' : 'en');
  const phone =
    echo &&
    (view === 'phone' ||
      (view !== 'desktop' && matchMedia('(max-width: 760px) and (orientation: portrait)').matches));
  const videoFile = phone ? name.replace('echo-', 'echo-mobile-') : name;
  cinema.classList.toggle('phone', phone);
  byId('movie-layout').hidden = !echo;
  byId('movie-layout').textContent = phone ? c.watchDesktop : c.watchPhone;
  history.replaceState(null, '', tourURL(id, phone ? 'phone' : 'desktop'));
  locationURL.search = location.search;
  byId('movie-title').textContent = c[id];
  document.title = 'Glean · ' + c[id];
  byId('movie-credit').textContent = echo ? c.echoCredit : c.recordingCredit;
  byId('movie-error').hidden = true;
  byId('movie-next').textContent = c.next + c[next];
  byId('movie-next').href = tourURL(next);
  byId('movie-download').href = videoFile + '.mp4';
  byId('movie-captions').href = name + '.vtt';
  byId('movie-play').hidden = false;
  unloadMovie();
  byId('movie-line').hidden = false;
  byId('movie-line').textContent = echo ? c.whatNext : c.why;
  movie.poster = (phone ? 'mobile-echo-' : echo ? 'daily-echo-' : 'desktop-') + lang + '.png';
  if (!cinema.open) cinema.showModal();
  const controller = new AbortController();
  movieRequest = controller;
  byId('movie-play').disabled = true;
  try {
    // Let the browser buffer from the MP4 directly on hosts that support seeking.
    // On a basic file server a local blob keeps timeline navigation functional.
    const stream = await byteRanges;
    if (controller.signal.aborted) return;
    let source = videoFile + '.mp4';
    if (!stream) {
      const response = await fetch(source, { signal: controller.signal });
      if (!response.ok) throw Error('Film unavailable');
      const file = await response.blob();
      if (controller.signal.aborted) return;
      source = URL.createObjectURL(file);
    }
    movie.onloadedmetadata = () => {
      if (position) movie.currentTime = Math.min(position, movie.duration);
    };
    movie.src = source;
    // The MP4 includes captions. On narrow screens also show them at reading size.
    const captions = document.createElement('track');
    captions.kind = 'metadata';
    captions.srclang = lang === 'zh' ? 'zh-CN' : 'en';
    captions.src = name + '.vtt';
    // Keep the embedded captions visible if the extra WebVTT file is unavailable.
    const useEmbedded = () => {
      if (!controller.signal.aborted) byId('movie-line').hidden = true;
    };
    captions.onerror = useEmbedded;
    captions.onload = () => {
      if (!captions.track.cues?.length) useEmbedded();
    };
    movie.append(captions);
    captions.track.mode = 'hidden';
    captions.track.oncuechange = () => {
      if (controller.signal.aborted) return;
      const cue = captions.track.activeCues?.[0];
      if (!cue) return;
      byId('movie-line').textContent = cue.text;
    };
    byId('movie-play').disabled = false;
    if (playNow) void movie.play().catch(() => {});
  } catch {
    if (!controller.signal.aborted) movieFailed();
  }
}
function videoLink(event) {
  if (event.ctrlKey || event.shiftKey || event.metaKey || event.altKey) return;
  event.preventDefault();
  showTour(new URL(event.currentTarget.href).searchParams.get('tour'), true);
}
for (const link of [...tourLinks, byId('movie-next')]) link.addEventListener('click', videoLink);
byId('movie-play').addEventListener('click', () => void movie.play().catch(() => {}));
movie.addEventListener('play', () => {
  byId('movie-play').hidden = true;
});
movie.addEventListener('error', () => {
  if (movie.getAttribute('src')) movieFailed();
});
function movieFailed() {
  byId('movie-line').hidden = true;
  // Browsers without H.264 support can still offer both files.
  byId('movie-error').hidden = false;
  byId('movie-play').hidden = true;
  const release = 'https://github.com/bearea/Glean/releases/download/v0.1.2/';
  for (const id of ['movie-download', 'movie-captions']) {
    const link = byId(id);
    link.href = release + new URL(link.href).pathname.split('/').at(-1);
  }
}
byId('movie-close').addEventListener('click', () => cinema.close());
cinema.addEventListener('click', (event) => {
  if (event.target === cinema) cinema.close();
});
cinema.addEventListener('close', () => {
  unloadMovie();
  locationURL.searchParams.delete('tour');
  locationURL.searchParams.delete('view');
  history.replaceState(null, '', locationURL);
  document.title = c.title;
});
byId('movie-layout').addEventListener('click', () => {
  const target = cinema.classList.contains('phone') ? 'desktop' : 'phone';
  showTour('echo', !movie.paused, movie.currentTime, target);
});
byId('movie-lang').addEventListener('click', switchLanguage);
language.addEventListener('click', (event) => {
  if (event.ctrlKey || event.shiftKey || event.metaKey || event.altKey) return;
  event.preventDefault();
  switchLanguage();
});
byId('quote').addEventListener('click', () => {
  const cue = track.cues[3];
  if (!audio.paused && clip === cue) stop();
  else playClip(cue);
});
byId('source').addEventListener('click', () => {
  if (track) {
    query.value = 'Maya';
    search();
  }
});
byId('portrait').addEventListener('click', (event) => {
  if (event.ctrlKey || event.shiftKey || event.metaKey || event.altKey) return;
  event.preventDefault();
  showTour('echo', true, 0, 'phone');
});
function switchLanguage() {
  const index = c.hints.indexOf(query.value);
  lang = lang === 'en' ? 'zh' : 'en';
  if (index >= 0) query.value = copy[lang].hints[index];
  locationURL.searchParams.set('lang', lang);
  history.replaceState(null, '', locationURL);
  localize();
  if (cinema.open)
    showTour(
      locationURL.searchParams.get('tour'),
      !movie.paused,
      movie.currentTime,
      locationURL.searchParams.get('view'),
    );
}
// All media are served together. Reuse the audio response headers without
// downloading an extra probe or waiting for the audio body to finish.
const sampleAudio = fetch('release.mp3');
const byteRanges = sampleAudio.then(
  (response) => response.ok && response.headers.get('accept-ranges') === 'bytes',
  () => false,
);
localize();
showTour(locationURL.searchParams.get('tour'), false, 0, locationURL.searchParams.get('view'));
try {
  // A local blob stays seekable even on static servers without byte-range support.
  const [response, sound] = await Promise.all([fetch('sample.json'), sampleAudio]);
  if (!response.ok || !sound.ok) throw Error('Sample unavailable');
  const url = URL.createObjectURL(await sound.blob());
  audio.src = url;
  window.addEventListener('pagehide', (event) => {
    if (!event.persisted) URL.revokeObjectURL(url);
  });
  track = await response.json();
  bars = track.peaks.map((peak, i) => {
    const line = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    const size = Math.max(1, peak);
    line.setAttribute('d', 'M' + (5 * i + 2.5) + ' ' + (35 - size) + 'V' + (35 + size));
    return line;
  });
  waveform.replaceChildren(...bars);
  byId('duration').textContent = time(track.duration);
  seek.max = String(track.duration);
  query.value = c.hints[0];
  byId('quote').disabled = query.disabled = play.disabled = seek.disabled = false;
  localize();
} catch {
  notice.textContent = c.failed;
  query.disabled = play.disabled = seek.disabled = true;
}
