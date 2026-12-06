// What the Rooms screen shows when POST /rooms fails (live bug: duplicate room name → 400).
// Run: npm test
import assert from 'node:assert/strict';
import { afterEach, describe, it } from 'node:test';

import { HttpApiClient } from '../../api/client.ts';
import { formatActionError } from '../errorText.ts';

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

function client(): HttpApiClient {
  return new HttpApiClient({ baseUrl: 'https://backend.test/api/v1', token: 't', timeoutMs: 1000 });
}

async function addRoomMessage(respond: () => Promise<Response>): Promise<string> {
  globalThis.fetch = (async () => respond()) as typeof fetch;
  try {
    await client().createRoom({ name: 'Kitchen' });
  } catch (e) {
    return formatActionError('Could not add the room', e);
  }
  assert.fail('expected createRoom to reject');
}

describe('Add room error message', () => {
  it('a duplicate name (400 INVALID_INPUT from the backend) says the name is taken, not a network problem', async () => {
    const msg = await addRoomMessage(async () =>
      new Response(
        JSON.stringify({
          error: { code: 'INVALID_INPUT', message: 'name: another room already has this name', request_id: 'r1' },
        }),
        { status: 400, headers: { 'Content-Type': 'application/json' } },
      ),
    );
    assert.doesNotMatch(msg, /couldn't reach the server/);
    assert.equal(
      msg,
      'Could not add the room. A room with that name already exists, so use a different name or take photos in the existing room.',
    );
  });

  it('any other 400 keeps the generic invalid-entry sentence', async () => {
    const msg = await addRoomMessage(async () =>
      new Response(JSON.stringify({ error: { code: 'INVALID_INPUT', message: 'name: too long' } }), { status: 400 }),
    );
    assert.equal(msg, 'Could not add the room. That entry could not be accepted, so change it before trying again.');
  });

  it('a 400 without an envelope is an unexpected reply, not a network failure', async () => {
    const msg = await addRoomMessage(async () => new Response('<html>Bad Request</html>', { status: 400 }));
    assert.doesNotMatch(msg, /couldn't reach the server/);
  });

  it('only a failed fetch (no HTTP response) says the server could not be reached', async () => {
    const msg = await addRoomMessage(async () => {
      throw new TypeError('Network request failed');
    });
    assert.match(msg, /couldn't reach the server/);
  });
});
