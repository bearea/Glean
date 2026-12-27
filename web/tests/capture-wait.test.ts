import test from 'node:test';
import assert from 'node:assert/strict';
import { microphone } from '../src/audio';

async function fixture() {
  const events: string[] = [],
    commands: any[] = [],
    warnings: string[] = [];
  let node: any;
  const track = {
    readyState: 'live',
    onended: null as null | (() => void),
    stop() {
      events.push('track-stop');
      this.readyState = 'ended';
    },
  };
  Object.defineProperty(globalThis, 'navigator', {
    configurable: true,
    value: {
      mediaDevices: {
        getUserMedia: async () => ({ getTracks: () => [track], getAudioTracks: () => [track] }),
      },
    },
  });
  (globalThis as any).AudioWorkletNode = class extends EventTarget {
    port = {
      onmessage: null as any,
      postMessage: (command: any) => commands.push(command),
      close: () => events.push('port-close'),
    };
    constructor() {
      super();
      node = this;
    }
    connect() {}
    disconnect() {
      events.push('disconnect');
    }
  };
  const context = Object.assign(new EventTarget(), {
    state: 'running',
    audioWorklet: { addModule: async () => {} },
    createMediaStreamSource: () => ({ connect() {}, disconnect() {} }),
    createGain: () => ({ connect() {}, disconnect() {}, gain: { value: 1 } }),
    destination: {},
  });
  const abort = new AbortController();
  const mic = await microphone(
    context as any,
    (pcm) => events.push('pcm:' + pcm.length),
    () => events.push('ended'),
    'recording',
    undefined,
    undefined,
    { signal: abort.signal, onWarning: (message) => warnings.push(message) },
  );
  const ack = (id: number) => {
    node.port.onmessage({ data: Float32Array.from([0.1, 0.2]).buffer });
    node.port.onmessage({ data: { type: 'drained', id } });
  };
  return {
    events,
    commands,
    warnings,
    context,
    track,
    abort,
    mic,
    ack,
    get node() {
      return node;
    },
  };
}

test('ack after three-second warning still drains PCM before stop closes resources', async () => {
  const f = await fixture();
  let finished = false;
  const stopping = f.mic.stop().then(() => {
    finished = true;
  });
  await new Promise((resolve) => setTimeout(resolve, 3100));
  assert.equal(finished, false);
  assert.equal(f.warnings.length, 1);
  assert.deepEqual(f.events, []);
  f.ack(f.commands[0].id);
  await stopping;
  assert.equal(f.events[0], 'pcm:2');
  assert.ok(f.events.indexOf('disconnect') > 0);
  assert.equal(f.warnings.at(-1), '');
  assert.equal(f.node.port.onmessage, null);
});
test('explicit cancellation rejects waiting barrier and clears capture without waiting for ack', async () => {
  const f = await fixture();
  const pause = f.mic.pause(),
    duplicate = f.mic.pause();
  assert.equal(pause, duplicate);
  assert.equal(f.commands.length, 1);
  const rejected = assert.rejects(pause, { name: 'AbortError' });
  f.abort.abort();
  await rejected;
  await f.mic.stop();
  assert.ok(f.events.includes('track-stop'));
  assert.equal(f.node.port.onmessage, null);
});
for (const reason of ['context', 'track', 'processor'])
  test(`real ${reason} closure releases pending drain`, async () => {
    const f = await fixture(),
      stopping = f.mic.stop(),
      rejected = assert.rejects(stopping, /已关闭|已断开|已失败/);
    if (reason === 'context') {
      f.context.state = 'closed';
      f.context.dispatchEvent(new Event('statechange'));
    } else if (reason === 'track') {
      f.track.readyState = 'ended';
      f.track.onended?.();
    } else f.node.dispatchEvent(new Event('processorerror'));
    await rejected;
    assert.equal(f.events.filter((e) => e === 'ended').length, 1);
    assert.equal(f.node.port.onmessage, null);
    assert.ok(f.events.includes('track-stop'));
  });
for (const state of ['suspended', 'interrupted'])
  test(`${state}: user resume/stop resumes context, still requires real Worklet ACK`, async () => {
    const f = await fixture();
    let resumes = 0;
    (f.context as any).resume = async () => {
      resumes++;
      f.context.state = 'running';
    };
    f.context.state = state;
    const resuming = f.mic.resume();
    await new Promise((r) => setImmediate(r));
    assert.equal(resumes, 1);
    assert.equal(f.commands[0].type, 'resume');
    f.ack(f.commands[0].id);
    await resuming;
    f.context.state = state;
    let done = false;
    const ending = f.mic.stop().then(() => (done = true));
    await new Promise((r) => setImmediate(r));
    assert.equal(resumes, 2);
    assert.equal(done, false);
    assert.equal(f.commands[1].type, 'stop');
    f.ack(f.commands[1].id);
    await ending;
    assert.equal(done, true);
  });
test('closed source before stop never manufactures a confirmed drain', async () => {
  const f = await fixture();
  f.context.state = 'closed';
  f.context.dispatchEvent(new Event('statechange'));
  await assert.rejects(f.mic.stop(), /已关闭/);
  assert.equal(f.commands.length, 0);
});
