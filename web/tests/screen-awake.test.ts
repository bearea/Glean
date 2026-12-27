import test from 'node:test';
import assert from 'node:assert/strict';
import { ScreenAwakeController } from '../src/screenAwake';
import type { ScreenAwakeEnvironment, ScreenSentinel } from '../src/screenAwake';
class Sentinel implements ScreenSentinel {
  released = false;
  releases = 0;
  listeners = new Set<() => void>();
  async release() {
    this.releases++;
    this.systemRelease();
  }
  systemRelease() {
    this.released = true;
    for (const listener of [...this.listeners]) listener();
  }
  addEventListener(_type: 'release', listener: () => void) {
    this.listeners.add(listener);
  }
  removeEventListener(_type: 'release', listener: () => void) {
    this.listeners.delete(listener);
  }
}
const settled = () => new Promise((resolve) => setImmediate(resolve));
function fixture(enabled = true) {
  const jobs: Array<{ resolve: (s: ScreenSentinel) => void; reject: () => void }> = [];
  let visible = true,
    listener: (hidden?: boolean) => void = () => {},
    removed = 0;
  const env: ScreenAwakeEnvironment = {
    request: () =>
      new Promise((resolve, reject) =>
        jobs.push({ resolve, reject: () => reject(new Error('denied')) }),
      ),
    visible: () => visible,
    listen: (fn) => {
      listener = fn;
      return () => {
        removed++;
      };
    },
  };
  const changes: string[] = [];
  const c = new ScreenAwakeController(env, enabled, (s) => changes.push(s.status));
  return {
    c,
    env,
    jobs,
    changes,
    get removed() {
      return removed;
    },
    visibility(value: boolean) {
      visible = value;
      listener();
    },
    pagehide() {
      listener(true);
    },
    pageshow() {
      listener();
    },
  };
}
test('unsupported and rejected locks are honest; rejection does not spin retry', async () => {
  const env: ScreenAwakeEnvironment = { visible: () => true, listen: () => () => {} };
  const no = new ScreenAwakeController(env, true, () => {});
  no.setRecording(true);
  assert.equal(no.state.status, 'unsupported');
  no.dispose();
  const f = fixture();
  f.c.setRecording(true);
  assert.equal(f.jobs.length, 1);
  f.jobs[0].reject();
  await settled();
  assert.equal(f.c.state.status, 'unavailable');
  assert.equal(f.jobs.length, 1);
  f.c.dispose();
});
test('request is immediate in click, duplicate requests are coalesced', async () => {
  const f = fixture();
  f.c.setRecording(true);
  f.c.setRecording(true);
  assert.equal(f.jobs.length, 1);
  const lock = new Sentinel();
  f.jobs[0].resolve(lock);
  await settled();
  assert.equal(f.c.state.status, 'active');
  f.c.dispose();
  assert.equal(lock.releases, 1);
  assert.equal(f.removed, 1);
});
test('late request after pause/cancel is released without becoming active', async () => {
  for (const action of ['pause', 'disable', 'dispose']) {
    const f = fixture();
    f.c.setRecording(true);
    if (action === 'pause') f.c.setRecording(false);
    else if (action === 'disable') f.c.setEnabled(false);
    else f.c.dispose();
    const lock = new Sentinel();
    f.jobs[0].resolve(lock);
    await settled();
    assert.equal(lock.releases, 1);
    assert.notEqual(f.c.state.status, 'active');
    assert.equal(f.jobs.length, 1);
    f.c.dispose();
  }
});
test('pause then resume while pending never owns stale lock and queues only one replacement', async () => {
  const f = fixture();
  f.c.setRecording(true);
  f.c.setRecording(false);
  f.c.setRecording(true);
  assert.equal(f.jobs.length, 1);
  const old = new Sentinel();
  f.jobs[0].resolve(old);
  await settled();
  assert.equal(old.releases, 1);
  assert.equal(f.jobs.length, 2);
  const current = new Sentinel();
  f.jobs[1].resolve(current);
  await settled();
  assert.equal(f.c.state.status, 'active');
  old.systemRelease();
  assert.equal(f.c.state.status, 'active');
  f.c.dispose();
  assert.equal(current.releases, 1);
});
test('system release never reacquires until visible or user action', async () => {
  const f = fixture();
  f.c.setRecording(true);
  const lock = new Sentinel();
  f.jobs[0].resolve(lock);
  await settled();
  lock.systemRelease();
  await settled();
  assert.equal(f.c.state.status, 'unavailable');
  assert.equal(f.jobs.length, 1);
  f.pageshow();
  assert.equal(f.jobs.length, 2);
  f.jobs[1].reject();
  await settled();
  assert.equal(f.jobs.length, 2);
  f.c.dispose();
});
test('hidden releases only enhancement, visible reacquires while intent active', async () => {
  const f = fixture();
  f.c.setRecording(true);
  const lock = new Sentinel();
  f.jobs[0].resolve(lock);
  await settled();
  f.visibility(false);
  assert.equal(lock.releases, 1);
  assert.equal(f.jobs.length, 1);
  f.visibility(true);
  assert.equal(f.jobs.length, 2);
  f.jobs[1].resolve(new Sentinel());
  await settled();
  assert.equal(f.c.state.status, 'active');
  f.c.setRecording(false);
  f.visibility(false);
  f.visibility(true);
  assert.equal(f.jobs.length, 2);
  f.c.dispose();
});
test('pagehide releases even before document visibility updates; pageshow may recover', async () => {
  const f = fixture();
  f.c.setRecording(true);
  const lock = new Sentinel();
  f.jobs[0].resolve(lock);
  await settled();
  f.pagehide();
  assert.equal(lock.releases, 1);
  f.pageshow();
  assert.equal(f.jobs.length, 2);
  f.c.dispose();
  const late = new Sentinel();
  f.jobs[1].resolve(late);
  await settled();
  assert.equal(late.releases, 1);
});
test('rapid hide/show then stale rejection gets one replacement and dispose fences all events', async () => {
  const f = fixture();
  f.c.setRecording(true);
  f.visibility(false);
  f.visibility(true);
  f.visibility(false);
  f.visibility(true);
  assert.equal(f.jobs.length, 1);
  f.jobs[0].reject();
  await settled();
  assert.equal(f.jobs.length, 2);
  f.c.dispose();
  f.c.dispose();
  f.pageshow();
  f.c.setRecording(true);
  f.c.setEnabled(true);
  assert.equal(f.jobs.length, 2);
  const late = new Sentinel();
  f.jobs[1].resolve(late);
  await settled();
  assert.equal(late.releases, 1);
  assert.equal(f.removed, 1);
});
test('desktop default opt-out can explicitly enable, settings toggles preserve single flight', async () => {
  const f = fixture(false);
  f.c.setRecording(true);
  assert.equal(f.jobs.length, 0);
  f.c.setEnabled(true);
  assert.equal(f.jobs.length, 1);
  f.c.setEnabled(false);
  f.c.setEnabled(true);
  f.jobs[0].resolve(new Sentinel());
  await settled();
  assert.equal(f.jobs.length, 2);
  const lock = new Sentinel();
  f.jobs[1].resolve(lock);
  await settled();
  f.c.setEnabled(false);
  assert.equal(lock.releases, 1);
  assert.equal(f.c.state.status, 'off');
  f.c.dispose();
});
test('already released sentinel and synchronous API refusal do not leak or retry', async () => {
  const f = fixture();
  f.c.setRecording(true);
  const lock = new Sentinel();
  lock.released = true;
  f.jobs[0].resolve(lock);
  await settled();
  assert.equal(f.c.state.status, 'unavailable');
  f.c.dispose();
  const env: ScreenAwakeEnvironment = {
    visible: () => true,
    listen: () => () => {},
    request: () => {
      throw new Error('policy');
    },
  };
  const c = new ScreenAwakeController(env, true, () => {});
  c.setRecording(true);
  await settled();
  assert.equal(c.state.status, 'unavailable');
  c.dispose();
});
test('enabling while paused or hidden normalizes stale off status', () => {
  const f = fixture(false);
  f.c.setEnabled(true);
  assert.equal(f.c.state.status, 'idle');
  assert.equal(f.jobs.length, 0);
  f.c.setEnabled(false);
  f.c.setRecording(true);
  f.visibility(false);
  f.c.setEnabled(true);
  assert.equal(f.c.state.status, 'idle');
  assert.equal(f.jobs.length, 0);
  f.c.dispose();
  const c = new ScreenAwakeController(
    { visible: () => true, listen: () => () => {} },
    false,
    () => {},
  );
  c.setEnabled(true);
  assert.equal(c.state.status, 'unsupported');
  c.dispose();
});
test('pending lock settling between pagehide and visibility update cannot reacquire', async () => {
  const f = fixture();
  f.c.setRecording(true);
  f.pagehide();
  const stale = new Sentinel();
  f.jobs[0].resolve(stale);
  await settled();
  assert.equal(stale.releases, 1);
  assert.equal(f.jobs.length, 1);
  f.c.setRecording(true);
  assert.equal(f.jobs.length, 1);
  f.pageshow();
  assert.equal(f.jobs.length, 2);
  f.c.dispose();
  f.jobs[1].reject();
  await settled();
});
