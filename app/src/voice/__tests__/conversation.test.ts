// The Ask conversation id outlives the Ask screen and resets per capture session (MASTER_SPEC §7.7).
// Run: npm test
import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { getConversationId, resetConversation, setConversationId } from '../conversation.ts';

describe('conversation id', () => {
  it('starts empty, keeps the last id, and resets', () => {
    resetConversation();
    assert.equal(getConversationId(), null);
    setConversationId('00000000-0000-4000-8000-000000000001');
    assert.equal(getConversationId(), '00000000-0000-4000-8000-000000000001');
    resetConversation();
    assert.equal(getConversationId(), null);
  });
});
