import type {
  AssistantResponse,
  ErrorCode,
  ErrorEnvelope,
  FrameAccepted,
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
  renameRoom(roomId: string, body: RoomRename): Promise<Room>;
  deleteRoom(roomId: string): Promise<void>;
  /** `uris` are cached JPEGs on the phone; at most 20 per call (§7.1). */
  uploadReferenceFrames(roomId: string, uris: string[]): Promise<ReferenceFramesResult>;
  clearReferenceFrames(roomId: string): Promise<ReferenceFramesResult>;
  startSession(): Promise<SessionStarted>;
  stopSession(sessionId: string): Promise<SessionStopped>;
  getSession(sessionId: string): Promise<SessionInfo>;
  /** 202 with an intake status; never a promise of analysis (§7.3). */
  uploadFrame(frame: FrameUpload): Promise<FrameAccepted>;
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

/** React Native's FormData accepts {uri, name, type} file parts; the DOM typings do not know it. */
function jpegPart(uri: string, name: string): Blob {
  return { uri, name, type: 'image/jpeg' } as unknown as Blob;
}

export interface HttpClientOptions {
  baseUrl: string; // ends in /api/v1, no trailing slash
  token: string;
  timeoutMs: number;
}

export class HttpApiClient implements ApiClient {
  readonly mode = 'real' as const;

  // A plain field, not a parameter property: node --experimental-strip-types (npm test) cannot run those.
  private readonly opts: HttpClientOptions;

  constructor(opts: HttpClientOptions) {
    this.opts = opts;
  }

  private async request<T>(method: string, path: string, body?: unknown): Promise<T> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.opts.timeoutMs);
    // FormData goes as-is so fetch sets the multipart boundary itself.
    const isForm = typeof FormData !== 'undefined' && body instanceof FormData;
    let res: Response;
    let data: unknown = null;
    try {
      res = await fetch(`${this.opts.baseUrl}${path}`, {
        method,
        headers: {
          Authorization: `Bearer ${this.opts.token}`,
          Accept: 'application/json',
          ...(body !== undefined && !isForm ? { 'Content-Type': 'application/json' } : {}),
        },
        body: body === undefined ? undefined : isForm ? (body as FormData) : JSON.stringify(body),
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
      // fetch may reject with a non-Error; reading .message off undefined would escape as a TypeError.
      const reason = e instanceof Error ? e.message : typeof e === 'string' ? e : 'request failed';
      throw new ApiError('NETWORK', `Cannot reach the backend: ${reason}`);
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
  renameRoom(roomId: string, body: RoomRename) {
    return this.request<Room>('PATCH', `/rooms/${encodeURIComponent(roomId)}`, body);
  }
  deleteRoom(roomId: string) {
    return this.request<void>('DELETE', `/rooms/${encodeURIComponent(roomId)}`);
  }
  uploadReferenceFrames(roomId: string, uris: string[]) {
    const form = new FormData();
    uris.forEach((uri, i) => form.append('images', jpegPart(uri, `ref-${i}.jpg`)));
    return this.request<ReferenceFramesResult>('POST', `/rooms/${encodeURIComponent(roomId)}/reference-frames`, form);
  }
  clearReferenceFrames(roomId: string) {
    return this.request<ReferenceFramesResult>('DELETE', `/rooms/${encodeURIComponent(roomId)}/reference-frames`);
  }
  startSession() {
    return this.request<SessionStarted>('POST', '/vision/sessions', {});
  }
  stopSession(sessionId: string) {
    return this.request<SessionStopped>('POST', `/vision/sessions/${encodeURIComponent(sessionId)}/stop`);
  }
  getSession(sessionId: string) {
    return this.request<SessionInfo>('GET', `/vision/sessions/${encodeURIComponent(sessionId)}`);
  }
  uploadFrame(frame: FrameUpload) {
    const form = new FormData();
    form.append('session_id', frame.session_id);
    form.append('frame_id', frame.frame_id);
    form.append('captured_at', frame.captured_at);
    form.append('image', jpegPart(frame.uri, `${frame.frame_id}.jpg`));
    return this.request<FrameAccepted>('POST', '/vision/frames', form);
  }
  visionStatus() {
    return this.request<VisionStatus>('GET', '/vision/status');
  }
  query(body: QueryText) {
    return this.request<AssistantResponse>('POST', '/assistant/query', body);
  }
}
