import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';
import assert from 'node:assert/strict';
const source = readFileSync(new URL('../public/capture-worklet.js', import.meta.url), 'utf8');
for (const sampleRate of [16000, 44100, 48000])
  test(`batched capture preserves every sample and drain order at ${sampleRate}Hz`, () => {
    const messages: any[] = [];
    let Processor: any;
    vm.runInNewContext(source, {
      sampleRate,
      Float32Array,
      AudioWorkletProcessor: class {
        port = {
          postMessage: (data: any, transfer?: any[]) => {
            if (data instanceof ArrayBuffer) {
              assert.equal(transfer?.[0], data);
              messages.push(structuredClone(data, { transfer: transfer! }));
            } else messages.push(data);
          },
          onmessage: null,
        };
      },
      registerProcessor: (_: string, p: any) => (Processor = p),
    });
    const capture = new Processor(),
      expected: number[] = [];
    const feed = (n: number) => {
      for (let q = 0; q < n; q++) {
        const left = Float32Array.from({ length: 128 }, (_, i) => Math.sin((q * 128 + i) * 0.01)),
          right = Float32Array.from(left, (v) => v * 0.25);
        expected.push(...Float32Array.from(left, (v, i) => v / 2 + right[i] / 2));
        capture.process([[left, right]]);
      }
    };
    feed(101);
    capture.port.onmessage({ data: { type: 'pause', id: 1 } });
    assert.equal(messages.at(-1).type, 'drained');
    assert.equal(messages.at(-1).id, 1);
    const paused = messages.length;
    capture.process([[new Float32Array(128).fill(1)]]);
    assert.equal(messages.length, paused);
    capture.port.onmessage({ data: { type: 'resume', id: 2 } });
    feed(17);
    capture.port.onmessage({ data: { type: 'stop', id: 3 } });
    const actual = messages
      .filter((x) => x instanceof ArrayBuffer)
      .flatMap((x) => Array.from(new Float32Array(x)));
    assert.deepEqual(actual, expected);
    assert.equal(messages.at(-1).id, 3);
    assert.ok(messages.filter((x) => x instanceof ArrayBuffer).length < 118 / 2);
  });

test('ten-minute capture keeps callback count proportional to 20ms batches', () => {
  let Processor: any,
    callbacks = 0,
    samples = 0;
  vm.runInNewContext(source, {
    sampleRate: 48000,
    Float32Array,
    AudioWorkletProcessor: class {
      port = {
        postMessage: (data: any, transfer?: any[]) => {
          if (data instanceof ArrayBuffer) {
            callbacks++;
            samples += data.byteLength / 4;
            structuredClone(data, { transfer: transfer! });
          }
        },
        onmessage: null,
      };
    },
    registerProcessor: (_: string, p: any) => (Processor = p),
  });
  const capture = new Processor(),
    input = [[new Float32Array(128).fill(0.25)]];
  for (let quantum = 0; quantum < (48000 * 600) / 128; quantum++) capture.process(input);
  capture.port.onmessage({ data: { type: 'stop', id: 1 } });
  assert.equal(samples, 48000 * 600);
  assert.equal(callbacks, 50 * 600);
});
