// Tests for iOS VoiceOver announcements and speech coordination (#180, NFR-7).
// Run: npm test
import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import {
  type AnnounceRuntime,
  announceIos,
  deliverAnswer,
  formatHealthStatus,
  formatPhotoCount,
  formatSessionSummary,
} from '../announce.ts';

function fakeRuntime(os: string, screenReader = false, throwCheck = false): {
  runtime: AnnounceRuntime;
  announced: string[];
} {
  const announced: string[] = [];
  return {
    announced,
    runtime: {
      os,
      announce: (msg) => announced.push(msg),
      isScreenReaderEnabled: async () => {
        if (throwCheck) throw new Error('unavailable');
        return screenReader;
      },
    },
  };
}

describe('announceIos', () => {
  it('announces non-empty messages on iOS', () => {
    const { runtime, announced } = fakeRuntime('ios');
    assert.equal(announceIos(runtime, '  Ready to look around.  '), true);
    assert.equal(announceIos(runtime, ''), false);
    assert.equal(announceIos(runtime, null), false);
    assert.deepEqual(announced, ['Ready to look around.']);
  });

  it('does not announce on Android so accessibilityLiveRegion never duplicates', () => {
    const { runtime, announced } = fakeRuntime('android');
    assert.equal(announceIos(runtime, 'Backend OK.'), false);
    assert.deepEqual(announced, []);
  });
});

describe('deliverAnswer', () => {
  it('announces instead of calling expo-speech when iOS VoiceOver is enabled', async () => {
    const { runtime, announced } = fakeRuntime('ios', true);
    const spoken: string[] = [];
    const mode = await deliverAnswer(runtime, 'I last saw the keys in the Kitchen.', (t) => spoken.push(t));
    assert.equal(mode, 'announced');
    assert.deepEqual(announced, ['I last saw the keys in the Kitchen.']);
    assert.deepEqual(spoken, []);
  });

  it('speaks with expo-speech when iOS VoiceOver is off', async () => {
    const { runtime, announced } = fakeRuntime('ios', false);
    const spoken: string[] = [];
    const mode = await deliverAnswer(runtime, 'I last saw the keys in the Kitchen.', (t) => spoken.push(t));
    assert.equal(mode, 'spoken');
    assert.deepEqual(announced, []);
    assert.deepEqual(spoken, ['I last saw the keys in the Kitchen.']);
  });

  it('speaks with expo-speech on Android and when VoiceOver query fails', async () => {
    const android = fakeRuntime('android', true);
    const spokenAndroid: string[] = [];
    assert.equal(
      await deliverAnswer(android.runtime, 'Answer', (t) => spokenAndroid.push(t)),
      'spoken',
    );
    assert.deepEqual(android.announced, []);
    assert.deepEqual(spokenAndroid, ['Answer']);

    const errIos = fakeRuntime('ios', false, true);
    const spokenFallback: string[] = [];
    assert.equal(
      await deliverAnswer(errIos.runtime, 'Answer', (t) => spokenFallback.push(t)),
      'spoken',
    );
    assert.deepEqual(spokenFallback, ['Answer']);
  });
});

describe('announcement formatters', () => {
  it('formats health, capture summary, and room photo count', () => {
    assert.equal(formatHealthStatus('ok', 'contract 0.2.0, db ok'), 'Backend OK. contract 0.2.0, db ok');
    assert.equal(formatHealthStatus('error', 'TIMEOUT: timed out'), 'Backend unavailable. TIMEOUT: timed out');
    assert.equal(
      formatSessionSummary(12, 4),
      'Session stopped. Server received 12 photos, analyzed 4.',
    );
    assert.equal(formatPhotoCount(3, 20), '3 of 20 photos taken');
  });
});
