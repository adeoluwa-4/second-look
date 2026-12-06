/**
 * API types for the SecondLook app.
 *
 * These are hand-written mirrors of the Pydantic models in
 * shared/secondlook_shared/contracts/ (MASTER_SPEC §7.1-7.3, CONTRACT_VERSION 0.3.0).
 * They must be regenerated from the backend OpenAPI schema (scripts/gen_types.sh)
 * or updated by hand in the same PR whenever the contracts change.
 *
 * Only the models the app uses are mirrored. UUIDs and datetimes are strings
 * (ISO 8601 with offset). Unknown values are null, never empty strings.
 */

export const CONTRACT_VERSION = '0.3.0';

export type UUID = string;
export type IsoDateTime = string;

// §7.1 error envelope
export type ErrorCode =
  | 'INVALID_INPUT'
  | 'INVALID_MEDIA'
  | 'UNAUTHORIZED'
  | 'NOT_FOUND'
  | 'SESSION_CLOSED'
  | 'PAYLOAD_TOO_LARGE'
  | 'RATE_LIMITED'
  | 'MODEL_UNAVAILABLE'
  | 'STORAGE_UNAVAILABLE'
  | 'TIMEOUT'
  | 'INTERNAL';

export interface ErrorEnvelope {
  error: {
    code: ErrorCode;
    message: string;
    request_id: string;
  };
}

// §7.2 #1 GET /health
export type DbPing = 'ok' | 'timeout' | 'unreachable' | 'not_configured';
export type WorkerState = 'warm' | 'cold' | 'not_deployed' | 'unknown' | 'mock';

export interface HealthResponse {
  status: string;
  db: string;
  db_ping: DbPing; // #142: bounded SELECT 1 (1 s)
  db_ping_ms: number | null;
  workers: {
    vision: string;
    text: string;
    stt: string;
    vision_state: WorkerState; // #142: Modal containers running or not
    text_state: WorkerState;
  };
  contract_version: string;
  config: { cap_per_min: number; vision_model: string };
}

// §7.3 Room (POST/GET/PATCH /rooms)
export interface Room {
  room_id: UUID;
  name: string; // 1-60 chars
  reference_count: number;
}

export interface RoomCreate {
  name: string;
}

// §7.2 #4 PATCH /rooms/{room_id}
export type RoomRename = RoomCreate;

// §7.2 #6, #7 reference frames
export interface ReferenceFramesResult {
  room_id: UUID;
  added?: number; // present on POST only
  reference_count: number;
  refs_version: number;
}

// §7.2 #8-10 capture sessions
export interface SessionStarted {
  session_id: UUID;
  started_at: IsoDateTime;
}

export interface SessionStopped {
  session_id: UUID;
  ended_at: IsoDateTime;
  frames_received: number;
  frames_analyzed: number;
}

// §7.2 #10 GET /vision/sessions/{id}: "session status + counts". Matches the backend's
// SessionInfo (M2-INT-02, #79); frames_pending counts frames queued or running.
export interface SessionInfo {
  session_id: UUID;
  status: 'open' | 'closed';
  started_at: IsoDateTime;
  ended_at: IsoDateTime | null;
  frames_received: number;
  frames_analyzed: number;
  frames_pending: number;
}

// §7.2 #11 POST /vision/frames (multipart). `uri` is the cached JPEG on the phone.
export interface FrameUpload {
  session_id: UUID;
  frame_id: UUID; // client-generated UUID v4
  captured_at: IsoDateTime;
  uri: string;
}

// §7.3 FrameAccepted (202 body of POST /vision/frames)
export type FrameStatus =
  | 'queued'
  | 'skipped_duplicate'
  | 'skipped_blurry'
  | 'dropped_queue_full'
  | 'already_received'
  | 'running'
  | 'completed'
  | 'failed'
  | 'expired';

export interface FrameAccepted {
  frame_id: UUID;
  status: FrameStatus; // intake outcome only; 202 never promises analysis
  is_anchor: boolean;
}

// §7.2 #12 GET /vision/status
export interface VisionStatus {
  queue_depth: number;
  running: number;
  calls_last_min: number;
  latest_completed_captured_at: IsoDateTime | null;
}

// §7.3 assistant query
export type Intent = 'find_item' | 'reject_match' | 'identify_person' | 'unknown';

export type Outcome =
  | 'answered'
  | 'no_match'
  | 'needs_clarification'
  | 'storage_unavailable'
  | 'unsupported';

export interface QueryText {
  text: string; // 1-500 chars
  input_mode: 'native_text' | 'typed';
  conversation_id?: UUID | null;
}

export interface Source {
  type: 'sighting';
  id: UUID;
  seen_at: IsoDateTime;
}

export interface AssistantResponse {
  request_id: UUID;
  conversation_id: UUID;
  transcript: string;
  input_mode: 'native_text' | 'whisper_audio' | 'typed';
  outcome: Outcome;
  answer: string; // the one sentence shown AND spoken
  intent: Intent;
  item: string | null;
  attributes: string[];
  sources: Source[];
  has_more_matches: boolean;
  still_processing: boolean;
}
