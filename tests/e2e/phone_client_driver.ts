// The phone half of tests/e2e/test_phone_flow.py (#149): the app's own HttpApiClient and upload
// policy (CaptureLoop, uploadThenDiscard) drive a real backend over HTTP on localhost.
//
// Run by the pytest, which starts the backend and writes the plan (rooms, JPEGs, frame script,
// questions). Node has fetch and FormData built in; the one shim is React Native's file part:
// RN's FormData sends {uri, name, type} as a file part named `name` with Content-Type `type`,
// so the shim reads the file at `uri` and appends it the same way.
//
// Prints one JSON line with what happened; exits non-zero on the first failed check.
import assert from 'node:assert/strict';
import { existsSync, readFileSync, rmSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

import { ApiError, HttpApiClient } from '../../app/src/api/client.ts';
import {
  CAPTURE_INTERVAL_MS,
  CaptureLoop,
  MAX_FRAME_BYTES,
  MAX_IN_FLIGHT,
  MAX_REFERENCE_BATCH,
  uploadThenDiscard,
  uuidV4,
} from '../../app/src/camera/uploadPolicy.ts';

interface PlanFrame {
  name: string;
  uri: string;
  fault?: 'network_before' | 'response_lost';
}
interface PlanQuestion {
  say: string;
  conversation: string; // questions with the same key share a conversation_id, as on the Ask screen
  input_mode?: 'typed' | 'native_text';
}
interface Plan {
  base_url: string;
  token: string;
  rooms: Record<string, string[]>; // room name -> reference photo URIs
  over_limit: string[]; // MAX_REFERENCE_BATCH + 1 URIs
  full_batch: string[]; // MAX_REFERENCE_BATCH URIs
  frames: PlanFrame[];
  oversized: string[];
  late: string;
  questions: PlanQuestion[];
}

// ---- React Native FormData file parts
type RnFile = { uri: string; name: string; type: string };
const NodeFormData = globalThis.FormData;
class RnFormData extends NodeFormData {
  append(name: string, value: unknown, filename?: string): void {
    if (typeof value === 'object' && value !== null && 'uri' in value && !(value instanceof Blob)) {
      const file = value as RnFile;
      const bytes = readFileSync(fileURLToPath(file.uri));
      super.append(name, new Blob([bytes], { type: file.type }), file.name);
      return;
    }
    if (filename === undefined) super.append(name, value as string);
    else super.append(name, value as Blob, filename);
  }
}
globalThis.FormData = RnFormData as typeof FormData;

// ---- Network faults, injected below the client (where the phone's radio would fail)
const realFetch = globalThis.fetch;
const faults = new Map<string, PlanFrame['fault']>(); // frame_id -> fault for its first attempt
const attempts = new Map<string, number>();
const seen: Array<{ method: string; path: string; contentType: string | null; auth: string | null }> = [];
globalThis.fetch = (async (input: RequestInfo | URL, init: RequestInit = {}) => {
  const url = new URL(String(input));
  const headers = new Headers(init.headers);
  seen.push({
    method: init.method ?? 'GET',
    path: url.pathname,
    contentType: headers.get('Content-Type'),
    auth: headers.get('Authorization'),
  });
  let fid: string | null = null;
  if (init.body instanceof FormData) {
    const v = init.body.get('frame_id');
    fid = typeof v === 'string' ? v : null;
  }
  const n = fid ? (attempts.get(fid) ?? 0) + 1 : 0;
  if (fid) attempts.set(fid, n);
  const fault = fid && n === 1 ? faults.get(fid) : undefined;
  if (fault === 'network_before') throw new TypeError('Network request failed'); // RN's message
  const res = await realFetch(input, init);
  if (fault === 'response_lost') {
    await res.arrayBuffer(); // the server handled it; the 202 never reaches the phone
    throw new TypeError('Network request failed');
  }
  return res;
}) as typeof fetch;

const discard = (uri: string) => rmSync(fileURLToPath(uri), { force: true });
const fileSize = (uri: string) => readFileSync(fileURLToPath(uri)).length;

async function expectApiError(p: Promise<unknown>, code: string, httpStatus: number): Promise<void> {
  await assert.rejects(p, (e: unknown) => {
    assert.ok(e instanceof ApiError, `expected ApiError, got ${String(e)}`);
    assert.equal(e.code, code);
    assert.equal(e.httpStatus, httpStatus);
    assert.ok(e.requestId, 'error envelope carries request_id');
    return true;
  });
}

async function main(): Promise<void> {
  const plan: Plan = JSON.parse(readFileSync(process.argv[2], 'utf8'));
  const api = new HttpApiClient({ baseUrl: plan.base_url, token: plan.token, timeoutMs: 15000 });
  const out: Record<string, unknown> = {};

  // ---- auth: a wrong token is the §7.1 envelope
  const wrong = new HttpApiClient({ baseUrl: plan.base_url, token: 'not-the-token', timeoutMs: 15000 });
  await expectApiError(wrong.listRooms(), 'UNAUTHORIZED', 401);

  const health = await api.health();
  out.health = { status: health.status, contract_version: health.contract_version };

  // ---- A. Room setup (SetupRoomsScreen: createRoom, then one batch of photos per room)
  const roomIds: Record<string, string> = {};
  for (const [name, uris] of Object.entries(plan.rooms)) {
    const room = await api.createRoom({ name });
    assert.equal(room.name, name);
    roomIds[name] = room.room_id;
    const up = await uploadThenDiscard({
      send: () => api.uploadReferenceFrames(room.room_id, uris),
      discard: () => uris.forEach(discard),
    });
    assert.ok(up.ok, `reference upload for ${name} failed`);
    assert.equal(up.value.added, uris.length);
    assert.equal(up.value.reference_count, uris.length);
    assert.equal(up.attempts, 1);
    assert.ok(uris.every((u) => !existsSync(fileURLToPath(u))), 'reference photos deleted after upload');
  }
  out.room_ids = roomIds;

  // The 20-photo limit: 21 is a 4xx, not retried, and the photos are still deleted.
  assert.equal(plan.over_limit.length, MAX_REFERENCE_BATCH + 1);
  const spare = await api.createRoom({ name: 'Hallway' });
  const over = await uploadThenDiscard({
    send: () => api.uploadReferenceFrames(spare.room_id, plan.over_limit),
    discard: () => plan.over_limit.forEach(discard),
  });
  assert.ok(!over.ok);
  assert.deepEqual(over.result, { kind: 'rejected', httpStatus: 400 });
  assert.equal(over.attempts, 1);
  assert.equal((over.error as ApiError).code, 'INVALID_INPUT');
  assert.ok(plan.over_limit.every((u) => !existsSync(fileURLToPath(u))));
  // Exactly 20 is accepted; then the spare room is renamed, cleared and deleted.
  assert.equal(plan.full_batch.length, MAX_REFERENCE_BATCH);
  const full = await api.uploadReferenceFrames(spare.room_id, plan.full_batch);
  plan.full_batch.forEach(discard);
  assert.equal(full.added, MAX_REFERENCE_BATCH);
  assert.equal((await api.renameRoom(spare.room_id, { name: 'Hall' })).name, 'Hall');
  const cleared = await api.clearReferenceFrames(spare.room_id);
  assert.equal(cleared.reference_count, 0);
  assert.equal(await api.deleteRoom(spare.room_id), undefined); // 204
  await expectApiError(api.renameRoom(spare.room_id, { name: 'Gone' }), 'NOT_FOUND', 404);
  await expectApiError(api.createRoom({ name: 'Kitchen' }), 'INVALID_INPUT', 400); // name taken

  const rooms = await api.listRooms();
  out.rooms = rooms.map((r) => ({ name: r.name, reference_count: r.reference_count }));

  // ---- B. Capture (CaptureScreen: start, CaptureLoop at 1 s with 2 in flight, stop)
  const session = await api.startSession();
  const sessionId = session.session_id;
  const queue = [...plan.frames];
  const frames: Array<{ name: string; frame_id: string; captured_at: string; status: string; attempts: number }> = [];
  const loop = new CaptureLoop<{ plan: PlanFrame; frameId: string; capturedAt: string }>({
    intervalMs: CAPTURE_INTERVAL_MS,
    maxInFlight: MAX_IN_FLIGHT,
    capture: async () => {
      const next = queue.shift();
      if (!next) return null;
      const frameId = uuidV4();
      const capturedAt = new Date().toISOString(); // as CaptureScreen does
      if (next.fault) faults.set(frameId, next.fault);
      return { plan: next, frameId, capturedAt };
    },
    upload: async (f) => {
      const result = await uploadThenDiscard({
        send: () =>
          api.uploadFrame({ session_id: sessionId, frame_id: f.frameId, captured_at: f.capturedAt, uri: f.plan.uri }),
        discard: () => discard(f.plan.uri),
      });
      frames.push({
        name: f.plan.name,
        frame_id: f.frameId,
        captured_at: f.capturedAt,
        status: result.ok ? result.value.status : `error:${String((result.error as ApiError).code)}`,
        attempts: result.attempts,
      });
    },
  });
  const startedAt = Date.now();
  loop.start();
  while (queue.length > 0) await new Promise((r) => setTimeout(r, 100));
  await loop.stop(); // as CaptureScreen.stop: wait for uploads already started, then close
  const captureMs = Date.now() - startedAt;

  // Frames over 300 KB (CaptureScreen deletes these on the phone before this point). One just
  // over the cap is read and answered 413; one far over it is refused from Content-Length
  // before its body is read, and how fetch reports that depends on the HTTP stack.
  const oversized: Array<Record<string, unknown>> = [];
  for (const uri of plan.oversized) {
    const size = fileSize(uri);
    assert.ok(size > MAX_FRAME_BYTES);
    const big = await uploadThenDiscard({
      send: () =>
        api.uploadFrame({ session_id: sessionId, frame_id: uuidV4(), captured_at: new Date().toISOString(), uri }),
      discard: () => discard(uri),
    });
    assert.ok(!big.ok);
    const err = big.error as ApiError;
    oversized.push({ size, result: big.result, attempts: big.attempts, code: err.code, message: err.message });
  }
  out.oversized = oversized;

  const stopped = await api.stopSession(sessionId);
  // A frame after stop: 409 SESSION_CLOSED, not retried.
  const late = await uploadThenDiscard({
    send: () =>
      api.uploadFrame({ session_id: sessionId, frame_id: uuidV4(), captured_at: new Date().toISOString(), uri: plan.late }),
    discard: () => discard(plan.late),
  });
  assert.ok(!late.ok);
  assert.deepEqual(late.result, { kind: 'rejected', httpStatus: 409 }, `late frame: ${String(late.error)} ${(late.error as ApiError).code}`);
  assert.equal((late.error as ApiError).code, 'SESSION_CLOSED');

  // Queued work still finishes after stop (§5.3 B).
  let info = await api.getSession(sessionId);
  for (let i = 0; i < 100 && info.frames_pending > 0; i += 1) {
    await new Promise((r) => setTimeout(r, 100));
    info = await api.getSession(sessionId);
  }
  assert.equal(info.frames_pending, 0);
  assert.equal(info.status, 'closed');
  const vstatus = await api.visionStatus();
  out.capture = {
    session_id: sessionId,
    capture_ms: captureMs,
    frames,
    stopped,
    session: info,
    vision_status: vstatus,
  };

  // ---- C. Questions (AskScreen: one conversation_id per conversation, kept across turns)
  const conversations = new Map<string, string>();
  const answers: Array<Record<string, unknown>> = [];
  for (const q of plan.questions) {
    const r = await api.query({
      text: q.say,
      input_mode: q.input_mode ?? 'typed',
      conversation_id: conversations.get(q.conversation) ?? null,
    });
    conversations.set(q.conversation, r.conversation_id);
    answers.push({ say: q.say, conversation: q.conversation, ...r });
  }
  out.answers = answers;
  out.requests = seen;
  process.stdout.write(JSON.stringify(out) + '\n');
}

main().catch((e: unknown) => {
  process.stderr.write(`driver failed: ${e instanceof Error ? (e.stack ?? e.message) : String(e)}\n`);
  process.exit(1);
});
