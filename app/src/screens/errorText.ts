// Plain-language error messages for room setup and capture screens (MASTER_SPEC §7.1, §11, NFR-7).
// Pure TypeScript with no Expo/React runtime imports so it runs directly under `npm test`.
import type { ClientErrorCode } from '../api/client';
import type { ErrorCode } from '../api/types';

export type AppErrorCode = ErrorCode | ClientErrorCode;

export interface ErrorExplanation {
  /** One plain-language sentence for the person holding the phone. */
  text: string;
  /** Whether retrying the same request can help. */
  retryable: boolean;
}

export const ERROR_EXPLANATIONS: Record<AppErrorCode, ErrorExplanation> = {
  INVALID_INPUT: {
    text: 'That entry could not be accepted, so change it before trying again.',
    retryable: false,
  },
  INVALID_MEDIA: {
    text: 'That photo could not be read, so take a new photo instead of retrying.',
    retryable: false,
  },
  UNAUTHORIZED: {
    text: 'This app is not authorized to connect, so check the demo token in settings.',
    retryable: false,
  },
  NOT_FOUND: {
    text: 'That room or session is no longer available.',
    retryable: false,
  },
  SESSION_CLOSED: {
    text: 'That capture session has already ended, so start a new session instead.',
    retryable: false,
  },
  PAYLOAD_TOO_LARGE: {
    text: 'Those photos were too large to send, so try fewer or smaller photos.',
    retryable: false,
  },
  RATE_LIMITED: {
    text: 'SecondLook is getting too many requests right now, so wait a moment and try again.',
    retryable: true,
  },
  MODEL_UNAVAILABLE: {
    text: 'SecondLook is still starting up, so please try again in a moment.',
    retryable: true,
  },
  STORAGE_UNAVAILABLE: {
    text: "SecondLook couldn't reach its storage right now, so please try again.",
    retryable: true,
  },
  TIMEOUT: {
    text: 'SecondLook took too long to respond, so please try again.',
    retryable: true,
  },
  INTERNAL: {
    text: 'Something went wrong on SecondLook, so please try again.',
    retryable: true,
  },
  NETWORK: {
    text: "SecondLook couldn't reach the server, so check your connection and try again.",
    retryable: true,
  },
  BAD_RESPONSE: {
    text: 'SecondLook got an unexpected reply from the server, so please try again.',
    retryable: true,
  },
};

const FALLBACK_EXPLANATION: ErrorExplanation = {
  text: 'Something unexpected went wrong, so please try again.',
  retryable: true,
};

function readApiErrorCode(e: unknown): string | null {
  if (typeof e !== 'object' || e === null) return null;
  const name = (e as { name?: unknown }).name;
  const code = (e as { code?: unknown }).code;
  if (name === 'ApiError' && typeof code === 'string') return code;
  return null;
}

/** Backend message for POST/PATCH /rooms when another room has the name (ignoring case). */
const ROOM_NAME_TAKEN = /another room already has this name/i;

export const ROOM_NAME_TAKEN_EXPLANATION: ErrorExplanation = {
  text: 'A room with that name already exists, so use a different name or take photos in the existing room.',
  retryable: false,
};

/** Same rule as the backend: trim, collapse inner whitespace, compare ignoring case. */
export function normalizeRoomName(name: string): string {
  return name.split(/\s+/).filter(Boolean).join(' ').toLowerCase();
}

/** True when another room (not `exceptRoomId`) already has this name, so POST/PATCH would 400. */
export function isRoomNameTaken(
  rooms: ReadonlyArray<{ room_id: string; name: string }> | null,
  name: string,
  exceptRoomId?: string,
): boolean {
  const wanted = normalizeRoomName(name);
  return (rooms ?? []).some((r) => r.room_id !== exceptRoomId && normalizeRoomName(r.name) === wanted);
}

/** Map an API or unexpected error to one plain sentence and whether retrying can help. */
export function explainError(e: unknown): ErrorExplanation {
  const code = readApiErrorCode(e);
  if (code === 'INVALID_INPUT') {
    const message = (e as { message?: unknown }).message;
    if (typeof message === 'string' && ROOM_NAME_TAKEN.test(message)) return ROOM_NAME_TAKEN_EXPLANATION;
  }
  if (code !== null && Object.prototype.hasOwnProperty.call(ERROR_EXPLANATIONS, code)) {
    return ERROR_EXPLANATIONS[code as AppErrorCode];
  }
  return FALLBACK_EXPLANATION;
}

/** Format an action context with the plain-language error sentence. */
export function formatActionError(action: string, e: unknown): string {
  const cleanAction = action.replace(/\.+$/, '');
  return `${cleanAction}. ${explainError(e).text}`;
}

/** True when the error is an API 404 NOT_FOUND. */
export function isNotFoundError(e: unknown): boolean {
  return readApiErrorCode(e) === 'NOT_FOUND';
}

export const CAPTURE_NETWORK_GIVEUP_THRESHOLD = 3;

export const CAPTURE_NETWORK_WARNING =
  'Cannot reach SecondLook right now; photos taken now are deleted, not saved.';

export type CaptureFrameEvent = 'accepted' | 'gave_up' | 'rejected' | 'too_large';

export interface NetworkWarningState {
  consecutiveGiveUps: number;
  show: boolean;
}

export const INITIAL_NETWORK_WARNING: NetworkWarningState = {
  consecutiveGiveUps: 0,
  show: false,
};

/**
 * Track consecutive capture network give-ups: show the warning after 3 consecutive give-ups,
 * and clear it on the next accepted frame (new sessions reset to INITIAL_NETWORK_WARNING).
 */
export function nextNetworkWarningState(
  state: NetworkWarningState,
  event: CaptureFrameEvent,
): NetworkWarningState {
  if (event === 'accepted') return INITIAL_NETWORK_WARNING;
  if (event === 'gave_up') {
    const consecutiveGiveUps = state.consecutiveGiveUps + 1;
    return {
      consecutiveGiveUps,
      show: state.show || consecutiveGiveUps >= CAPTURE_NETWORK_GIVEUP_THRESHOLD,
    };
  }
  return { consecutiveGiveUps: 0, show: state.show };
}
