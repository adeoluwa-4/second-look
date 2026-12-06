// Unit tests for plain-language screen errors and capture network warning (no Expo runtime).
// Run: npm test
import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { ApiError } from '../../api/client.ts';
import {
  type AppErrorCode,
  CAPTURE_NETWORK_WARNING,
  ERROR_EXPLANATIONS,
  explainError,
  formatActionError,
  INITIAL_NETWORK_WARNING,
  isNotFoundError,
  nextNetworkWarningState,
} from '../errorText.ts';

const ALL_CODES: readonly AppErrorCode[] = [
  'INVALID_INPUT',
  'INVALID_MEDIA',
  'UNAUTHORIZED',
  'NOT_FOUND',
  'SESSION_CLOSED',
  'PAYLOAD_TOO_LARGE',
  'RATE_LIMITED',
  'MODEL_UNAVAILABLE',
  'STORAGE_UNAVAILABLE',
  'TIMEOUT',
  'INTERNAL',
  'NETWORK',
  'BAD_RESPONSE',
];

const NON_RETRYABLE: ReadonlySet<AppErrorCode> = new Set([
  'INVALID_INPUT',
  'INVALID_MEDIA',
  'UNAUTHORIZED',
  'NOT_FOUND',
  'SESSION_CLOSED',
  'PAYLOAD_TOO_LARGE',
]);

describe('explainError', () => {
  it('maps every §7.1 error code plus NETWORK and BAD_RESPONSE to one plain sentence without raw codes', () => {
    assert.deepEqual(Object.keys(ERROR_EXPLANATIONS).sort(), [...ALL_CODES].sort());

    for (const code of ALL_CODES) {
      const result = explainError(new ApiError(code, `raw backend detail for ${code}`, 500, 'req-1'));
      assert.equal(result.retryable, !NON_RETRYABLE.has(code), code);
      assert.ok(result.text.length > 0, code);
      assert.ok(result.text.endsWith('.'), `${code} should end with a period`);
      // Single sentence: no sentence-ending period followed by whitespace.
      assert.equal(/\.\s+\S/.test(result.text), false, `${code} should be one sentence`);
      assert.equal(result.text.includes(code), false, `${code} must not leak raw code`);
      assert.equal(result.text.includes('raw backend detail'), false, `${code} must not leak raw message`);
    }
  });

  it('falls back cleanly for unknown ApiError codes and non-API errors', () => {
    const unknownApi = explainError(new ApiError('FUTURE_ERROR' as AppErrorCode, 'raw detail'));
    assert.equal(unknownApi.text.includes('FUTURE_ERROR'), false);
    assert.equal(unknownApi.text.includes('raw detail'), false);
    assert.ok(unknownApi.text.endsWith('.'));

    const generic = explainError(new Error('TypeError: undefined is not a function'));
    assert.equal(generic.text.includes('TypeError'), false);
    assert.ok(generic.text.endsWith('.'));

    const nodeErr = Object.assign(new Error('connect ECONNREFUSED'), { code: 'ECONNREFUSED' });
    assert.equal(explainError(nodeErr).text.includes('ECONNREFUSED'), false);
    assert.equal(explainError('boom').text.includes('boom'), false);
  });

  it('formats action errors without raw CODE: message text', () => {
    const msg = formatActionError('Could not load rooms', new ApiError('NETWORK', 'Network request failed'));
    assert.ok(msg.startsWith('Could not load rooms. '));
    assert.equal(msg.includes('NETWORK:'), false);
    assert.equal(msg.includes('Network request failed'), false);
  });

  it('detects NOT_FOUND errors only for ApiError NOT_FOUND', () => {
    assert.equal(isNotFoundError(new ApiError('NOT_FOUND', 'Room missing', 404)), true);
    assert.equal(isNotFoundError(new ApiError('NETWORK', 'offline')), false);
    assert.equal(isNotFoundError(Object.assign(new Error('nope'), { code: 'NOT_FOUND' })), false);
  });
});

describe('nextNetworkWarningState', () => {
  it('shows the warning after 3 consecutive network give-ups and clears on the next accepted frame', () => {
    let state = INITIAL_NETWORK_WARNING;
    state = nextNetworkWarningState(state, 'gave_up');
    assert.equal(state.show, false);
    state = nextNetworkWarningState(state, 'gave_up');
    assert.equal(state.show, false);
    state = nextNetworkWarningState(state, 'gave_up');
    assert.equal(state.show, true);
    assert.ok(CAPTURE_NETWORK_WARNING.toLowerCase().includes('cannot reach secondlook'));
    assert.ok(CAPTURE_NETWORK_WARNING.toLowerCase().includes('deleted'));

    // Rejected or too_large does not clear an active warning; only accepted or new session clears it.
    state = nextNetworkWarningState(state, 'rejected');
    assert.equal(state.show, true);

    state = nextNetworkWarningState(state, 'accepted');
    assert.deepEqual(state, INITIAL_NETWORK_WARNING);
  });

  it('requires 3 consecutive give-ups without an intervening accepted, rejected, or too_large frame', () => {
    let state = INITIAL_NETWORK_WARNING;
    state = nextNetworkWarningState(state, 'gave_up');
    state = nextNetworkWarningState(state, 'gave_up');
    state = nextNetworkWarningState(state, 'rejected');
    state = nextNetworkWarningState(state, 'gave_up');
    assert.equal(state.show, false);
    state = nextNetworkWarningState(state, 'too_large');
    state = nextNetworkWarningState(state, 'gave_up');
    state = nextNetworkWarningState(state, 'gave_up');
    assert.equal(state.show, false);
    state = nextNetworkWarningState(state, 'gave_up');
    assert.equal(state.show, true);
  });
});
