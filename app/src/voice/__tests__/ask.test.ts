// The one-tap "Those aren't mine" button sends the same request as typing it (FR-12).
// Run: npm test
import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import type { AssistantResponse, Outcome } from '../../api/types.ts';
import { buildQuery, canRejectMatch, fieldAfterQuery, REJECT_MATCH_TEXT } from '../ask.ts';

const CONV = '00000000-0000-4000-8000-000000000001';

function reply(outcome: Outcome): AssistantResponse {
  return {
    request_id: '00000000-0000-4000-8000-000000000002',
    conversation_id: CONV,
    transcript: 'Where are my keys?',
    input_mode: 'typed',
    outcome,
    answer: 'Your keys were on the kitchen counter.',
    intent: 'find_item',
    item: 'keys',
    attributes: [],
    sources: [],
    has_more_matches: true,
    still_processing: false,
  };
}

describe('reject button request', () => {
  it('is the exact phrase the parser reads as reject_match', () => {
    assert.equal(REJECT_MATCH_TEXT, "Those aren't mine.");
  });

  it('is identical to typing the phrase, in the same conversation', () => {
    assert.deepEqual(buildQuery(REJECT_MATCH_TEXT, CONV), {
      text: "Those aren't mine.",
      input_mode: 'typed',
      conversation_id: CONV,
    });
    assert.deepEqual(buildQuery(REJECT_MATCH_TEXT, CONV), buildQuery("Those aren't mine.", CONV));
  });

  it('starts a conversation like any first question when there is no id', () => {
    assert.deepEqual(buildQuery('Where are my keys?', null), {
      text: 'Where are my keys?',
      input_mode: 'typed',
      conversation_id: null,
    });
  });
});

describe('when the reject button is shown', () => {
  it('only after an answered outcome', () => {
    assert.equal(canRejectMatch(reply('answered')), true);
    for (const o of ['no_match', 'needs_clarification', 'storage_unavailable', 'unsupported'] as const) {
      assert.equal(canRejectMatch(reply(o)), false, o);
    }
    assert.equal(canRejectMatch(null), false);
  });
});

describe('question field after a request', () => {
  it('typed question: cleared on success, kept on failure', () => {
    assert.equal(fieldAfterQuery('Where are my keys?', 'Where are my keys?', true, true), '');
    assert.equal(fieldAfterQuery('Where are my keys?', 'Where are my keys?', true, false), 'Where are my keys?');
  });

  it('reject button: never overwrites what the user typed', () => {
    assert.equal(fieldAfterQuery('where is my wal', REJECT_MATCH_TEXT, false, true), 'where is my wal');
    assert.equal(fieldAfterQuery('where is my wal', REJECT_MATCH_TEXT, false, false), 'where is my wal');
  });

  it('reject button: an empty field stays empty on success and holds the phrase on failure', () => {
    assert.equal(fieldAfterQuery('', REJECT_MATCH_TEXT, false, true), '');
    assert.equal(fieldAfterQuery('  ', REJECT_MATCH_TEXT, false, false), REJECT_MATCH_TEXT);
  });
});
