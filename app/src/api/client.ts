import type {
  AssistantResponse,
  ErrorCode,
  ErrorEnvelope,
  HealthResponse,
  QueryText,
  Room,
  RoomCreate,
  SessionStarted,
  SessionStopped,
  VisionStatus,
} from './types';

/** Client-side failures that never come from the server envelope. */
export type ClientErrorCode = 'NETWORK' | 'BAD_RESPONSE';

/** Every failed API call throws this, with the §7.1 envelope fields when the server sent one. */
export class ApiError extends Error {
  readonly code: ErrorCode | ClientErrorCode;
  readonly httpStatus: number | null;
  readonly requestId: string | null;

  constructor(
    code: ErrorCode | ClientErrorCode,
    message: string,
    httpStatus: number | null = null,
    requestId: string | null = null,
  ) {
    super(message);
    this.name = 'ApiError';
    this.code = code;
    this.httpStatus = httpStatus;
    this.requestId = requestId;
  }
}

/** The operations the app calls. Fake and HTTP clients both implement it. */
export interface ApiClient {
  readonly mode: 'fake' | 'real';
  health(): Promise<HealthResponse>;
  listRooms(): Promise<Room[]>;
  createRoom(body: RoomCreate): Promise<Room>;
  startSession(): Promise<SessionStarted>;
  stopSession(sessionId: string): Promise<SessionStopped>;
  visionStatus(): Promise<VisionStatus>;
  query(body: QueryText): Promise<AssistantResponse>;
}

function isErrorEnvelope(value: unknown): value is ErrorEnvelope {
  if (typeof value !== 'object' || value === null) return false;
  const err = (value as { error?: unknown }).error;
  return (
    typeof err === 'object' &&
    err !== null &&
    typeof (err as { code?: unknown }).code === 'string' &&
    typeof (err as { message?: unknown }).message === 'string'
  );
}

export interface HttpClientOptions {
  baseUrl: string; // ends in /api/v1, no trailing slash
  token: string;
  timeoutMs: number;
}

export class HttpApiClient implements ApiClient {
  readonly mode = 'real' as const;

  constructor(private readonly opts: HttpClientOptions) {}

  private async request<T>(method: string, path: string, body?: unknown): Promise<T> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.opts.timeoutMs);
    let res: Response;
    let data: unknown = null;
    try {
      res = await fetch(`${this.opts.baseUrl}${path}`, {
        method,
        headers: {
          Authorization: `Bearer ${this.opts.token}`,
          Accept: 'application/json',
          ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        },
        body: body !== undefined ? JSON.stringify(body) : undefined,
        signal: controller.signal,
      });
      // The timer also covers reading the body, so a stalled body ends in TIMEOUT.
      if (res.status !== 204) {
        try {
          data = await res.json();
        } catch {
          data = null;
        }
      }
    } catch (e) {
      if (controller.signal.aborted) {
        throw new ApiError('TIMEOUT', `No response after ${this.opts.timeoutMs / 1000} s`);
      }
      throw new ApiError('NETWORK', `Cannot reach the backend: ${(e as Error).message}`);
    } finally {
      clearTimeout(timer);
    }
    if (controller.signal.aborted) {
      throw new ApiError('TIMEOUT', `No response after ${this.opts.timeoutMs / 1000} s`);
    }

    if (res.status === 204) return undefined as T;

    if (!res.ok) {
      if (isErrorEnvelope(data)) {
        const { code, message, request_id } = data.error;
        throw new ApiError(code, message, res.status, request_id ?? null);
      }
      throw new ApiError('BAD_RESPONSE', `HTTP ${res.status} without an error envelope`, res.status);
    }
    if (data === null) {
      throw new ApiError('BAD_RESPONSE', `HTTP ${res.status} with no JSON body`, res.status);
    }
    return data as T;
  }

  health() {
    return this.request<HealthResponse>('GET', '/health');
  }
  listRooms() {
    return this.request<Room[]>('GET', '/rooms');
  }
  createRoom(body: RoomCreate) {
    return this.request<Room>('POST', '/rooms', body);
  }
  startSession() {
    return this.request<SessionStarted>('POST', '/vision/sessions', {});
  }
  stopSession(sessionId: string) {
    return this.request<SessionStopped>('POST', `/vision/sessions/${encodeURIComponent(sessionId)}/stop`);
  }
  visionStatus() {
    return this.request<VisionStatus>('GET', '/vision/status');
  }
  query(body: QueryText) {
    return this.request<AssistantResponse>('POST', '/assistant/query', body);
  }
}
