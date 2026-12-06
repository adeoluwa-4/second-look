// Unit tests for the phone cache and upload rules (MASTER_SPEC §10 "Phone cache", §11 upload rows).
// Run: npm test  (node --test with type stripping; no Expo runtime needed)
import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import {
  CaptureLoop,
  MAX_FRAME_BYTES,
  MAX_UPLOAD_RETRIES,
  choosePictureSize,
  classifyError,
  purgeDirectory,
  shouldRetry,
  tallyStatus,
  uploadThenDiscard,
  uuidV4,
} from '../uploadPolicy.ts';

const noSleep = () => Promise.resolve();

function apiError(httpStatus: number | null, code = 'X') {
  return Object.assign(new Error(code), { code, httpStatus });
}

describe('classifyError', () => {
  it('treats 4xx as rejected (no retry)', () => {
    for (const s of [400, 401, 404, 409, 413, 415]) {
      assert.deepEqual(classifyError(apiError(s)), { kind: 'rejected', httpStatus: s });
    }
  });
  it('treats 5xx, network, timeout and unknown errors as transient', () => {
    assert.equal(classifyError(apiError(500)).kind, 'transient');
    assert.equal(classifyError(apiError(503)).kind, 'transient');
    assert.equal(classifyError(apiError(null, 'NETWORK')).kind, 'transient');
    assert.equal(classifyError(apiError(null, 'TIMEOUT')).kind, 'transient');
    assert.equal(classifyError(new Error('boom')).kind, 'transient');
    assert.equal(classifyError('weird').kind, 'transient');
  });
});

describe('shouldRetry', () => {
  it('retries a transient failure at most MAX_UPLOAD_RETRIES times', () => {
    assert.equal(MAX_UPLOAD_RETRIES, 2);
    const t = { kind: 'transient' } as const;
    assert.equal(shouldRetry(t, 1), true);
    assert.equal(shouldRetry(t, 2), true);
    assert.equal(shouldRetry(t, 3), false);
  });
  it('never retries accepted or rejected', () => {
    assert.equal(shouldRetry({ kind: 'accepted' }, 1), false);
    assert.equal(shouldRetry({ kind: 'rejected', httpStatus: 409 }, 1), false);
  });
});

describe('uploadThenDiscard', () => {
  function harness(results: Array<'ok' | number | 'network'>) {
    let sends = 0;
    let discards = 0;
    const deps = {
      send: async () => {
        const r = results[sends];
        sends += 1;
        if (r === 'ok') return { status: 'queued' };
        if (r === 'network') throw apiError(null, 'NETWORK');
        throw apiError(r as number);
      },
      discard: () => {
        discards += 1;
      },
      sleep: noSleep,
    };
    return { deps, counts: () => ({ sends, discards }) };
  }

  it('deletes the cached file after a 202', async () => {
    const h = harness(['ok']);
    const out = await uploadThenDiscard(h.deps);
    assert.equal(out.ok, true);
    assert.deepEqual(h.counts(), { sends: 1, discards: 1 });
  });

  it('deletes after a 4xx and does not retry', async () => {
    const h = harness([409]);
    const out = await uploadThenDiscard(h.deps);
    assert.equal(out.ok, false);
    assert.equal(out.attempts, 1);
    assert.deepEqual(h.counts(), { sends: 1, discards: 1 });
  });

  it('retries the same upload on 5xx/network, then succeeds and deletes once', async () => {
    const h = harness([503, 'network', 'ok']);
    const out = await uploadThenDiscard(h.deps);
    assert.equal(out.ok, true);
    assert.equal(out.attempts, 3);
    assert.deepEqual(h.counts(), { sends: 3, discards: 1 });
  });

  it('deletes after the final failed retry (1 try + 2 retries)', async () => {
    const h = harness([500, 'network', 502, 'ok']);
    const out = await uploadThenDiscard(h.deps);
    assert.equal(out.ok, false);
    assert.equal(out.attempts, 3);
    assert.deepEqual(h.counts(), { sends: 3, discards: 1 });
  });

  it('still deletes when discard is the only thing that runs (send throws synchronously)', async () => {
    let discards = 0;
    const out = await uploadThenDiscard({
      send: () => {
        throw apiError(400);
      },
      discard: () => {
        discards += 1;
      },
      sleep: noSleep,
    });
    assert.equal(out.ok, false);
    assert.equal(discards, 1);
  });

  it('a throwing discard does not reject the upload result', async () => {
    const out = await uploadThenDiscard({
      send: async () => 'fine',
      discard: () => {
        throw new Error('disk');
      },
      sleep: noSleep,
    });
    assert.equal(out.ok, true);
  });

  it('stops retrying when aborted and still deletes', async () => {
    let discards = 0;
    let aborted = false;
    let sends = 0;
    const out = await uploadThenDiscard({
      send: async () => {
        sends += 1;
        aborted = true;
        throw apiError(503);
      },
      discard: () => {
        discards += 1;
      },
      sleep: noSleep,
      isAborted: () => aborted,
    });
    assert.equal(out.ok, false);
    assert.equal(sends, 1);
    assert.equal(discards, 1);
  });
});

describe('purgeDirectory (restart and interruption cleanup)', () => {
  it('deletes every entry and reports the count, tolerating failures', () => {
    const deleted: string[] = [];
    const entry = (name: string, fail = false) => ({
      delete: () => {
        if (fail) throw new Error('busy');
        deleted.push(name);
      },
    });
    const n = purgeDirectory({ exists: true, list: () => [entry('a'), entry('b', true), entry('c')] });
    assert.equal(n, 2);
    assert.deepEqual(deleted, ['a', 'c']);
  });
  it('is a no-op for a missing directory', () => {
    assert.equal(
      purgeDirectory({
        exists: false,
        list: () => {
          throw new Error('should not list');
        },
      }),
      0,
    );
  });
});

describe('CaptureLoop (1 fps capture with bounded in-flight uploads)', () => {
  function makeLoop(maxInFlight = 2) {
    const captured: number[] = [];
    const pending: Array<() => void> = [];
    let n = 0;
    const loop = new CaptureLoop<number>({
      intervalMs: 1000,
      maxInFlight,
      capture: async () => {
        n += 1;
        captured.push(n);
        return n;
      },
      upload: (frame) =>
        new Promise<void>((resolve) => {
          pending.push(() => resolve());
          void frame;
        }),
      setTimer: () => 1,
      clearTimer: () => {},
    });
    return { loop, captured, pending };
  }

  it('skips a tick when maxInFlight uploads are pending (no disk build-up)', async () => {
    const { loop, captured, pending } = makeLoop(2);
    loop.start();
    await loop.tick();
    await loop.tick();
    const r = await loop.tick();
    assert.equal(r, 'skipped_busy');
    assert.deepEqual(captured, [1, 2]);
    pending.shift()!();
    await new Promise<void>((r2) => setImmediate(() => r2()));
    assert.equal(await loop.tick(), 'captured');
    assert.deepEqual(captured, [1, 2, 3]);
  });

  it('stop() ends ticks and waits for in-flight uploads', async () => {
    const { loop, pending } = makeLoop(2);
    loop.start();
    await loop.tick();
    let stopped = false;
    const p = loop.stop().then(() => {
      stopped = true;
    });
    await new Promise<void>((r) => setImmediate(() => r()));
    assert.equal(stopped, false);
    pending.shift()!();
    await p;
    assert.equal(stopped, true);
    assert.equal(await loop.tick(), 'stopped');
  });

  it('a failed capture does not stop the loop', async () => {
    let calls = 0;
    const loop = new CaptureLoop<number>({
      intervalMs: 1000,
      maxInFlight: 1,
      capture: async () => {
        calls += 1;
        if (calls === 1) throw new Error('camera busy');
        return calls;
      },
      upload: async () => {},
      setTimer: () => 1,
      clearTimer: () => {},
    });
    loop.start();
    assert.equal(await loop.tick(), 'capture_failed');
    assert.equal(await loop.tick(), 'captured');
  });

  it('does not start overlapping captures', async () => {
    let release: () => void = () => {};
    const loop = new CaptureLoop<number>({
      intervalMs: 1000,
      maxInFlight: 3,
      capture: () =>
        new Promise<number>((resolve) => {
          release = () => resolve(1);
        }),
      upload: async () => {},
      setTimer: () => 1,
      clearTimer: () => {},
    });
    loop.start();
    const first = loop.tick();
    assert.equal(await loop.tick(), 'skipped_busy');
    release();
    assert.equal(await first, 'captured');
  });
});

describe('choosePictureSize', () => {
  it('prefers the smallest size whose long side is at least 640', () => {
    assert.equal(choosePictureSize(['3840x2160', '1280x720', '640x480', '352x288', 'Photo']), '640x480');
    assert.equal(choosePictureSize(['1920x1080', '1280x720', '320x240']), '1280x720');
  });
  it('falls back to presets, then undefined', () => {
    assert.equal(choosePictureSize(['Photo', 'High', 'Medium', 'Low']), 'Medium');
    assert.equal(choosePictureSize(['Photo']), undefined);
    assert.equal(choosePictureSize([]), undefined);
  });
  it('uses the largest small size when nothing reaches 640', () => {
    assert.equal(choosePictureSize(['320x240', '352x288']), '352x288');
  });
});

describe('misc', () => {
  it('frame limit matches §7.1 (300 KB)', () => {
    assert.equal(MAX_FRAME_BYTES, 300 * 1024);
  });
  it('uuidV4 has v4 shape', () => {
    const re = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
    for (let i = 0; i < 50; i += 1) assert.match(uuidV4(), re);
    assert.match(uuidV4(() => 0), re);
    assert.match(uuidV4(() => 0.999999), re);
  });
  it('tallyStatus counts statuses without mutating input', () => {
    const a = tallyStatus({}, 'queued');
    const b = tallyStatus(a, 'queued');
    assert.deepEqual(a, { queued: 1 });
    assert.deepEqual(b, { queued: 2 });
  });
});
