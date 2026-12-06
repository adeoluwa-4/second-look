import { noticeNext } from './fakeMemory';
import type { ApiClient } from './client';
import { ApiError } from './client';
import { FakeAssistant } from './fakeQuery';
import type {
  AssistantResponse,
  FrameAccepted,
  FrameStatus,
  FrameUpload,
  HealthResponse,
  QueryText,
  ReferenceFramesResult,
  Room,
  RoomCreate,
  RoomRename,
  SessionInfo,
  SessionStarted,
  SessionStopped,
  VisionStatus,
} from './types';
import { CONTRACT_VERSION } from './types';

// Canned responses for EXPO_PUBLIC_API_MODE=fake. Synthetic data only.

const FAKE_LATENCY_MS = 300;

function delay<T>(value: T): Promise<T> {
  return new Promise((resolve) => setTimeout(() => resolve(value), FAKE_LATENCY_MS));
}

function fail(code: ConstructorParameters<typeof ApiError>[0], message: string, status: number): Promise<never> {
  return Promise.reject(new ApiError(code, message, status));
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const MAX_REFERENCE_BATCH = 20;
// Intake statuses the fake cycles through so the Capture screen shows each 202 outcome.
const FAKE_INTAKE: FrameStatus[] = ['queued', 'queued', 'skipped_duplicate', 'queued', 'skipped_blurry'];

interface FakeSession {
  info: SessionInfo;
  frameIds: Set<string>;
}

let idCounter = 0;
function fakeUuid(): string {
  idCounter += 1;
  return `00000000-0000-4000-8000-${idCounter.toString(16).padStart(12, '0')}`;
}

export class FakeApiClient implements ApiClient {
  readonly mode = 'fake' as const;

  private rooms: Room[] = [
    { room_id: fakeUuid(), name: 'Kitchen', reference_count: 5 },
    { room_id: fakeUuid(), name: 'Living room', reference_count: 5 },
    { room_id: fakeUuid(), name: 'Bedroom', reference_count: 5 },
  ];
  private sessions = new Map<string, FakeSession>();
  private refsVersion = new Map<string, number>();
  private framesSeen = 0;
  private assistant = new FakeAssistant();

  private findRoom(roomId: string): Room | undefined {
    return this.rooms.find((r) => r.room_id === roomId);
  }

  private validName(name: string): string | null {
    const trimmed = name.trim();
    return trimmed.length >= 1 && trimmed.length <= 60 ? trimmed : null;
  }

  health(): Promise<HealthResponse> {
    return delay({
      status: 'ok',
      db: 'fake',
      db_ping: 'not_configured',
      db_ping_ms: null,
      workers: {
        vision: 'fake',
        text: 'fake',
        stt: 'disabled',
        vision_state: 'mock',
        text_state: 'mock',
      },
      contract_version: CONTRACT_VERSION,
      config: { cap_per_min: 20, vision_model: 'fake' },
    });
  }

  listRooms(): Promise<Room[]> {
    return delay(this.rooms.map((r) => ({ ...r })));
  }

  createRoom(body: RoomCreate): Promise<Room> {
    const name = this.validName(body.name);
    if (name === null) return fail('INVALID_INPUT', 'Room name must be 1-60 characters', 400);
    const room: Room = { room_id: fakeUuid(), name, reference_count: 0 };
    this.rooms = [...this.rooms, room];
    return delay({ ...room });
  }

  renameRoom(roomId: string, body: RoomRename): Promise<Room> {
    const room = this.findRoom(roomId);
    if (!room) return fail('NOT_FOUND', 'Unknown room', 404);
    const name = this.validName(body.name);
    if (name === null) return fail('INVALID_INPUT', 'Room name must be 1-60 characters', 400);
    const updated = { ...room, name };
    this.rooms = this.rooms.map((r) => (r.room_id === roomId ? updated : r));
    return delay({ ...updated });
  }

  deleteRoom(roomId: string): Promise<void> {
    if (!this.findRoom(roomId)) return fail('NOT_FOUND', 'Unknown room', 404);
    this.rooms = this.rooms.filter((r) => r.room_id !== roomId);
    this.refsVersion.delete(roomId);
    return delay(undefined);
  }

  uploadReferenceFrames(roomId: string, uris: string[]): Promise<ReferenceFramesResult> {
    const room = this.findRoom(roomId);
    if (!room) return fail('NOT_FOUND', 'Unknown room', 404);
    if (uris.length < 1 || uris.length > MAX_REFERENCE_BATCH) {
      return fail('INVALID_INPUT', `Send 1-${MAX_REFERENCE_BATCH} images per batch`, 400);
    }
    const refs_version = (this.refsVersion.get(roomId) ?? 0) + 1;
    this.refsVersion.set(roomId, refs_version);
    const reference_count = room.reference_count + uris.length;
    this.rooms = this.rooms.map((r) => (r.room_id === roomId ? { ...r, reference_count } : r));
    return delay({ room_id: roomId, added: uris.length, reference_count, refs_version });
  }

  clearReferenceFrames(roomId: string): Promise<ReferenceFramesResult> {
    if (!this.findRoom(roomId)) return fail('NOT_FOUND', 'Unknown room', 404);
    const refs_version = (this.refsVersion.get(roomId) ?? 0) + 1;
    this.refsVersion.set(roomId, refs_version);
    this.rooms = this.rooms.map((r) => (r.room_id === roomId ? { ...r, reference_count: 0 } : r));
    return delay({ room_id: roomId, reference_count: 0, refs_version });
  }

  startSession(): Promise<SessionStarted> {
    const session_id = fakeUuid();
    const started_at = new Date().toISOString();
    this.sessions.set(session_id, {
      info: {
        session_id,
        status: 'open',
        started_at,
        ended_at: null,
        frames_received: 0,
        frames_analyzed: 0,
        frames_pending: 0,
      },
      frameIds: new Set(),
    });
    return delay({ session_id, started_at });
  }

  stopSession(sessionId: string): Promise<SessionStopped> {
    const s = this.sessions.get(sessionId);
    if (!s) return fail('NOT_FOUND', 'Unknown session', 404);
    if (s.info.ended_at !== null) return fail('SESSION_CLOSED', 'Session already stopped', 409);
    s.info = { ...s.info, status: 'closed', ended_at: new Date().toISOString() };
    const { session_id, ended_at, frames_received, frames_analyzed } = s.info;
    return delay({ session_id, ended_at: ended_at as string, frames_received, frames_analyzed });
  }

  getSession(sessionId: string): Promise<SessionInfo> {
    const s = this.sessions.get(sessionId);
    if (!s) return fail('NOT_FOUND', 'Unknown session', 404);
    return delay({ ...s.info });
  }

  // Mirrors the §7.6 claim and §11 rows the phone must handle: unknown session 404, stopped
  // session 409, repeated frame_id 202 already_received, otherwise a cycling intake status.
  uploadFrame(frame: FrameUpload): Promise<FrameAccepted> {
    if (!UUID_RE.test(frame.frame_id) || Number.isNaN(Date.parse(frame.captured_at)) || !frame.uri) {
      return fail('INVALID_INPUT', 'frame_id, captured_at and image are required', 400);
    }
    const s = this.sessions.get(frame.session_id);
    if (!s) return fail('NOT_FOUND', 'Unknown session', 404);
    if (s.info.ended_at !== null) return fail('SESSION_CLOSED', 'Session is stopped', 409);
    if (s.frameIds.has(frame.frame_id)) {
      return delay({ frame_id: frame.frame_id, status: 'already_received', is_anchor: false });
    }
    s.frameIds.add(frame.frame_id);
    const status = FAKE_INTAKE[this.framesSeen % FAKE_INTAKE.length];
    this.framesSeen += 1;
    const analyzed = status === 'queued' ? 1 : 0;
    if (analyzed) noticeNext(); // fake mode: the pretend model remembers the next scripted item
    s.info = {
      ...s.info,
      frames_received: s.info.frames_received + 1,
      frames_analyzed: s.info.frames_analyzed + analyzed,
    };
    return delay({ frame_id: frame.frame_id, status, is_anchor: s.info.frames_received === 1 });
  }

  visionStatus(): Promise<VisionStatus> {
    return delay({ queue_depth: 0, running: 0, calls_last_min: 0, latest_completed_captured_at: null });
  }

  query(body: QueryText): Promise<AssistantResponse> {
    return delay(this.assistant.query(body));
  }
}
