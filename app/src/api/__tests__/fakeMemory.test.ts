// Fake-mode capture reveals the scripted items one per analysed frame, each once.
// Run: npm test
import assert from 'node:assert/strict';
import { beforeEach, describe, it } from 'node:test';

import { getRemembered, noticeNext, NOTICE_SCRIPT, resetRemembered, subscribeRemembered } from '../fakeMemory.ts';

describe('fake capture memory', () => {
  beforeEach(() => resetRemembered());

  it('starts empty and reveals the script in order, one item per call', () => {
    assert.equal(getRemembered().length, 0);
    assert.deepEqual(noticeNext(), NOTICE_SCRIPT[0]);
    assert.deepEqual(noticeNext(), NOTICE_SCRIPT[1]);
    assert.deepEqual(getRemembered(), NOTICE_SCRIPT.slice(0, 2));
  });

  it('stops at the end of the script and never repeats an item', () => {
    for (let i = 0; i < NOTICE_SCRIPT.length; i++) assert.notEqual(noticeNext(), null);
    assert.equal(noticeNext(), null);
    assert.equal(getRemembered().length, NOTICE_SCRIPT.length);
  });

  it('tells subscribers when something is remembered, and when it is reset', () => {
    let calls = 0;
    const off = subscribeRemembered(() => calls++);
    noticeNext();
    resetRemembered();
    off();
    noticeNext();
    assert.equal(calls, 2);
  });
});
