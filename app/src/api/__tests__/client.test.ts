// HttpApiClient against a fake fetch: auth headers, §7.1 error envelope, timeout, bad bodies (MASTER_SPEC §7.1).
// Run: npm test
import assert from 'node:assert/strict';
import { afterEach, describe, it } from 'node:test';

import { ApiError, HttpApiClient } from '../client.ts';

const BASE = 'https://backend.test/api/v1';
const TOKEN = 'demo-token';
const REQUEST_ID = '9b2c6a52-3f4e-4c1d-9a63-2f0b6f3e8d11';

interface Call {
  url: string;
  init: RequestInit;
}

const realFetch = globalThis.fetch;
let calls: Call[] = [];

/** Replace global fetch; `respond` gets each call and returns the response (or a promise of one). */
function fakeFetch(respond: (call: Call) => Response | Promise<Response>): void {
  calls = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const call = { url: String(input), init };
    calls.push(call);
    return respond(call);
  }) as typeof fetch;
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

/** Never settles until the request's signal aborts, then rejects like real fetch does. */
function hangUntilAborted(call: Call): Promise<Response> {
  return new Promise((_resolve, reject) => {
    call.init.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
  });
}

function client(timeoutMs = 1000): HttpApiClient {
  return new HttpApiClient({ baseUrl: BASE, token: TOKEN, timeoutMs });
}

function headersOf(call: Call): Record<string, string> {
  return call.init.headers as Record<string, string>;
}

async function rejection(p: Promise<unknown>): Promise<ApiError> {
  try {
    await p;
  } catch (e) {
    assert.ok(e instanceof ApiError, `expected ApiError, got ${String(e)}`);
    return e;
  }
  assert.fail('expected the call to reject');
}

afterEach(() => {
  globalThis.fetch = realFetch;
});

describe('HttpApiClient request headers', () => {
  it('sends the bearer token and Accept on every call, and the full URL', async () => {
    fakeFetch(() => json(200, []));
    await client().listRooms();
    assert.equal(calls.length, 1);
    assert.equal(calls[0].url, `${BASE}/rooms`);
    assert.equal(calls[0].init.method, 'GET');
    const h = headersOf(calls[0]);
    assert.equal(h.Authorization, `Bearer ${TOKEN}`);
    assert.equal(h.Accept, 'application/json');
    assert.equal(h['Content-Type'], undefined, 'no body, no Content-Type');
    assert.equal(calls[0].init.body, undefined);
  });

  it('sends a JSON body with Content-Type application/json', async () => {
    fakeFetch(() => json(201, { room_id: 'r1', name: 'Kitchen' }));
    await client().createRoom({ name: 'Kitchen' });
    const h = headersOf(calls[0]);
    assert.equal(calls[0].init.method, 'POST');
    assert.equal(h.Authorization, `Bearer ${TOKEN}`);
    assert.equal(h['Content-Type'], 'application/json');
    assert.deepEqual(JSON.parse(String(calls[0].init.body)), { name: 'Kitchen' });
  });

  it('sends multipart as FormData without a Content-Type, so fetch sets the boundary', async () => {
    fakeFetch(() => json(202, { status: 'accepted' }));
    await client().uploadFrame({
      session_id: 's1',
      frame_id: 'f1',
      captured_at: '2026-12-06T10:00:00Z',
      uri: 'file:///cache/f1.jpg',
    });
    const h = headersOf(calls[0]);
    assert.ok(calls[0].init.body instanceof FormData);
    assert.equal(h.Authorization, `Bearer ${TOKEN}`);
    assert.equal(h['Content-Type'], undefined);
  });

  it('URL-encodes path ids', async () => {
    fakeFetch(() => json(200, { room_id: 'a/b', name: 'X' }));
    await client().renameRoom('a/b', { name: 'X' });
    assert.equal(calls[0].url, `${BASE}/rooms/a%2Fb`);
  });
});

describe('HttpApiClient success bodies', () => {
  it('returns the parsed JSON body', async () => {
    fakeFetch(() => json(200, [{ room_id: 'r1', name: 'Kitchen' }]));
    assert.deepEqual(await client().listRooms(), [{ room_id: 'r1', name: 'Kitchen' }]);
  });

  it('resolves 204 to undefined without reading a body', async () => {
    fakeFetch(() => new Response(null, { status: 204 }));
    assert.equal(await client().deleteRoom('r1'), undefined);
  });

  it('rejects a non-JSON 2xx body as BAD_RESPONSE with the status', async () => {
    fakeFetch(() => new Response('<html>ok</html>', { status: 200, headers: { 'Content-Type': 'text/html' } }));
    const err = await rejection(client().health());
    assert.equal(err.code, 'BAD_RESPONSE');
    assert.equal(err.httpStatus, 200);
  });
});

describe('HttpApiClient error envelope (§7.1)', () => {
  it('maps the envelope to ApiError with code, message, status and request_id', async () => {
    fakeFetch(() =>
      json(404, { error: { code: 'NOT_FOUND', message: 'room not found', request_id: REQUEST_ID } }),
    );
    const err = await rejection(client().renameRoom('r404', { name: 'X' }));
    assert.equal(err.name, 'ApiError');
    assert.equal(err.code, 'NOT_FOUND');
    assert.equal(err.message, 'room not found');
    assert.equal(err.httpStatus, 404);
    assert.equal(err.requestId, REQUEST_ID);
  });

  it('passes each §7.1 code and request_id through unchanged', async () => {
    const cases = [
      [400, 'INVALID_INPUT'],
      [401, 'UNAUTHORIZED'],
      [409, 'SESSION_CLOSED'],
      [413, 'PAYLOAD_TOO_LARGE'],
      [415, 'INVALID_MEDIA'],
      [429, 'RATE_LIMITED'],
      [500, 'INTERNAL'],
      [503, 'MODEL_UNAVAILABLE'],
      [503, 'STORAGE_UNAVAILABLE'],
      [504, 'TIMEOUT'],
    ] as const;
    for (const [status, code] of cases) {
      const rid = `00000000-0000-4000-8000-${String(status).padStart(12, '0')}`;
      fakeFetch(() => json(status, { error: { code, message: `m-${code}`, request_id: rid } }));
      const err = await rejection(client().visionStatus());
      assert.equal(err.code, code);
      assert.equal(err.httpStatus, status);
      assert.equal(err.requestId, rid);
    }
  });

  it('gives requestId null when the envelope has no request_id', async () => {
    fakeFetch(() => json(401, { error: { code: 'UNAUTHORIZED', message: 'bad token' } }));
    const err = await rejection(client().health());
    assert.equal(err.code, 'UNAUTHORIZED');
    assert.equal(err.requestId, null);
  });

  it('treats JSON without a valid envelope as BAD_RESPONSE', async () => {
    fakeFetch(() => json(422, { detail: [{ msg: 'field required' }] }));
    const err = await rejection(client().query({ text: 'where are my keys', input_mode: 'typed' }));
    assert.equal(err.code, 'BAD_RESPONSE');
    assert.equal(err.httpStatus, 422);
    assert.equal(err.requestId, null);
  });

  it('treats a non-JSON error body (proxy HTML 502) as BAD_RESPONSE with the status', async () => {
    fakeFetch(() => new Response('<html>502 Bad Gateway</html>', { status: 502, headers: { 'Content-Type': 'text/html' } }));
    const err = await rejection(client().health());
    assert.equal(err.code, 'BAD_RESPONSE');
    assert.equal(err.httpStatus, 502);
    assert.match(err.message, /502/);
  });

  it('treats an empty error body as BAD_RESPONSE with the status', async () => {
    fakeFetch(() => new Response('', { status: 500 }));
    const err = await rejection(client().health());
    assert.equal(err.code, 'BAD_RESPONSE');
    assert.equal(err.httpStatus, 500);
  });
});

describe('HttpApiClient transport failures', () => {
  it('maps a rejected fetch to NETWORK', async () => {
    fakeFetch(() => Promise.reject(new TypeError('Network request failed')));
    const err = await rejection(client().health());
    assert.equal(err.code, 'NETWORK');
    assert.equal(err.httpStatus, null);
    assert.match(err.message, /Network request failed/);
  });

  it('maps a fetch rejected with a non-Error value to NETWORK, never a raw TypeError', async () => {
    for (const reason of [undefined, null, 'offline']) {
      fakeFetch(() => Promise.reject(reason));
      const err = await rejection(client().health());
      assert.equal(err.code, 'NETWORK');
      assert.doesNotMatch(err.message, /undefined|null/);
    }
  });

  it('aborts and throws TIMEOUT when no response arrives within timeoutMs', async () => {
    fakeFetch(hangUntilAborted);
    const started = Date.now();
    const err = await rejection(client(30).health());
    assert.equal(err.code, 'TIMEOUT');
    assert.equal(err.httpStatus, null);
    assert.equal(calls[0].init.signal?.aborted, true, 'the request signal was aborted');
    assert.ok(Date.now() - started < 1000, 'gave up near timeoutMs');
  });

  it('throws TIMEOUT when the headers arrive but the body stalls', async () => {
    fakeFetch((call) => {
      // A body that never finishes until the request is aborted, as real fetch does.
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(new TextEncoder().encode('{"status":'));
          call.init.signal?.addEventListener('abort', () =>
            controller.error(new DOMException('aborted', 'AbortError')),
          );
        },
      });
      return new Response(body, { status: 200, headers: { 'Content-Type': 'application/json' } });
    });
    const err = await rejection(client(30).health());
    assert.equal(err.code, 'TIMEOUT');
  });

  it('does not abort a request that finished before timeoutMs', async () => {
    fakeFetch(() => json(200, { status: 'ok' }));
    await client(30).health();
    await new Promise((r) => setTimeout(r, 60));
    assert.equal(calls[0].init.signal?.aborted, false, 'the timer was cleared');
  });
});
