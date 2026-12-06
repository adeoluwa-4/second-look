// VoiceOver announcements on iOS (MASTER_SPEC NFR-7). Run: npm test
import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { capturePhaseText, createAnnouncer, deliverAnswer, photoCountText } from '../announcer.ts';

function recorder() {
  const calls: string[] = [];
  return { calls, send: (m: string) => void calls.push(m) };
}

describe('createAnnouncer', () => {
  it('announces on iOS', () => {
    const r = recorder();
    const announce = createAnnouncer('ios', r.send);
    announce('Ready to look around.');
    announce('Looking around: one photo each second.');
    assert.deepEqual(r.calls, ['Ready to look around.', 'Looking around: one photo each second.']);
  });

  it('stays silent on Android, which reads the live regions', () => {
    const r = recorder();
    const announce = createAnnouncer('android', r.send);
    announce('Ready to look around.');
    assert.deepEqual(r.calls, []);
  });

  it('skips null, undefined and blank messages, and trims', () => {
    const r = recorder();
    const announce = createAnnouncer('ios', r.send);
    announce(null);
    announce(undefined);
    announce('   ');
    announce('  Backend OK.  ');
    assert.deepEqual(r.calls, ['Backend OK.']);
  });

  it('repeats the same message when asked again (a repeated question gets its answer again)', () => {
    const r = recorder();
    const announce = createAnnouncer('ios', r.send);
    announce('Your keys were in the kitchen.');
    announce('Your keys were in the kitchen.');
    assert.equal(r.calls.length, 2);
  });
});

describe('deliverAnswer', () => {
  it('announces and does not speak when a screen reader is on', () => {
    const a = recorder();
    const s = recorder();
    deliverAnswer('Your keys were in the kitchen.', true, { announce: a.send, speak: s.send });
    assert.deepEqual(a.calls, ['Your keys were in the kitchen.']);
    assert.deepEqual(s.calls, []);
  });

  it('speaks and does not announce when no screen reader is on (FR-11 unchanged)', () => {
    const a = recorder();
    const s = recorder();
    deliverAnswer('Your keys were in the kitchen.', false, { announce: a.send, speak: s.send });
    assert.deepEqual(a.calls, []);
    assert.deepEqual(s.calls, ['Your keys were in the kitchen.']);
  });
});

describe('state texts', () => {
  it('names every capture phase', () => {
    assert.equal(capturePhaseText('idle', false), 'Starting camera...');
    assert.equal(capturePhaseText('idle', true), 'Ready to look around.');
    assert.equal(capturePhaseText('starting', true), 'Starting session...');
    assert.equal(capturePhaseText('capturing', true), 'Looking around: one photo each second.');
    assert.equal(capturePhaseText('stopping', true), 'Finishing the last photos...');
  });

  it('counts reference photos', () => {
    assert.equal(photoCountText(3, 20), '3 of 20 photos taken');
  });
});
