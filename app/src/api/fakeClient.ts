import type { ApiClient } from './client';
import { ApiError } from './client';
import type {
  AssistantResponse,
  HealthResponse,
  QueryText,
  Room,
  RoomCreate,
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

let idCounter = 0;
function fakeUuid(): string {
  idCounter += 1;
  return `00000000-0000-4000-8000-${idCounter.toString(16).padStart(12, '0')}`;
}

export class FakeApiClient implements ApiClient {
  readonly mode = 'fake' as const;

  private rooms: Room[] = [
    { room_id: fakeUuid(), name: 'Kitchen', reference_count: 8 },
    { room_id: fakeUuid(), name: 'Living room', reference_count: 0 },
  ];
  private sessionStartedAt = new Map<string, string>();

  health(): Promise<HealthResponse> {
    return delay({
      status: 'ok',
      db: 'fake',
      workers: { vision: 'fake', text: 'fake', stt: 'disabled' },
      contract_version: CONTRACT_VERSION,
      config: { cap_per_min: 20, vision_model: 'fake' },
    });
  }

  listRooms(): Promise<Room[]> {
    return delay(this.rooms.map((r) => ({ ...r })));
  }

  createRoom(body: RoomCreate): Promise<Room> {
    const name = body.name.trim();
    if (name.length < 1 || name.length > 60) {
      return Promise.reject(new ApiError('INVALID_INPUT', 'Room name must be 1-60 characters', 400));
    }
    const room: Room = { room_id: fakeUuid(), name, reference_count: 0 };
    this.rooms = [...this.rooms, room];
    return delay({ ...room });
  }

  startSession(): Promise<SessionStarted> {
    const session_id = fakeUuid();
    const started_at = new Date().toISOString();
    this.sessionStartedAt.set(session_id, started_at);
    return delay({ session_id, started_at });
  }

  stopSession(sessionId: string): Promise<SessionStopped> {
    if (!this.sessionStartedAt.has(sessionId)) {
      return Promise.reject(new ApiError('NOT_FOUND', 'Unknown session', 404));
    }
    this.sessionStartedAt.delete(sessionId);
    return delay({
      session_id: sessionId,
      ended_at: new Date().toISOString(),
      frames_received: 0,
      frames_analyzed: 0,
    });
  }

  visionStatus(): Promise<VisionStatus> {
    return delay({ queue_depth: 0, running: 0, calls_last_min: 0, latest_completed_captured_at: null });
  }

  // Trigger words exercise every outcome the Ask screen handles; anything else is answered.
  // Wording follows the composer (FR-11, MASTER_SPEC §11): no ownership, time from seen_at.
  query(body: QueryText): Promise<AssistantResponse> {
    const text = body.text.toLowerCase();
    const base = {
      request_id: fakeUuid(),
      conversation_id: body.conversation_id ?? fakeUuid(),
      transcript: body.text,
      input_mode: body.input_mode,
      intent: 'find_item' as const,
      attributes: [],
      sources: [],
      has_more_matches: false,
      still_processing: false,
    };
    if (text.includes('umbrella')) {
      return delay({ ...base, outcome: 'no_match', answer: "I haven't seen the umbrella yet.", item: 'umbrella' });
    }
    if (text.includes("can't find it") || text.includes('thing')) {
      return delay({
        ...base,
        outcome: 'needs_clarification',
        answer: 'Which item are you looking for?',
        intent: 'unknown',
        item: null,
      });
    }
    if (text.includes('offline')) {
      return delay({
        ...base,
        outcome: 'storage_unavailable',
        answer: "I couldn't check the last sighting right now.",
        item: 'keys',
      });
    }
    const seenAt = new Date();
    seenAt.setHours(9, 40, 0, 0); // today 9:40 AM phone-local, matching the answer
    return delay({
      ...base,
      outcome: 'answered',
      answer: 'I last saw the keys on the counter in the kitchen at 9:40 AM.',
      item: 'keys',
      sources: [{ type: 'sighting', id: fakeUuid(), seen_at: seenAt.toISOString() }],
    });
  }
}
