// Pure capture/upload rules for the phone (no Expo or React imports, so they run under `npm test`).
//
// MASTER_SPEC §10 "Phone cache": delete the cached image after any 202 or 4xx, after the final
// failed upload retry, and on interruption and app restart; the same for reference uploads.
// MASTER_SPEC §11: network error or 5xx → retry the same frame_id at most 2 times, then delete;
// 4xx → delete and do not retry; 202 statuses (duplicate, blurry, queue full) are not errors.

/** §11: "retries same frame_id ≤ 2 times". */
export const MAX_UPLOAD_RETRIES = 2;
/** §7.1: frame ≤ 300 KB JPEG. Larger files are deleted on the phone instead of being sent. */
export const MAX_FRAME_BYTES = 300 * 1024;
/** §7.1: reference batch ≤ 20 images. */
export const MAX_REFERENCE_BATCH = 20;
/** §5.3 B: one frame every second. */
export const CAPTURE_INTERVAL_MS = 1000;
/** Uploads allowed in flight before a tick is skipped; keeps at most this many frames on disk. */
export const MAX_IN_FLIGHT = 2;
/** Pause between retries of the same upload. */
export const RETRY_DELAY_MS = 500;

export type AttemptResult =
  | { kind: 'accepted' }
  | { kind: 'rejected'; httpStatus: number } // 4xx: the server said no; retrying cannot help
  | { kind: 'transient' }; // network, timeout, 5xx, anything unexpected

/** Classify a thrown error (ApiError or anything else) by its HTTP status. */
export function classifyError(e: unknown): AttemptResult {
  if (typeof e === 'object' && e !== null) {
    const status = (e as { httpStatus?: unknown }).httpStatus;
    if (typeof status === 'number' && status >= 400 && status < 500) {
      return { kind: 'rejected', httpStatus: status };
    }
  }
  return { kind: 'transient' };
}

/** `attempt` is 1-based: attempt 1 is the first try, so a transient failure retries on attempts 1 and 2. */
export function shouldRetry(result: AttemptResult, attempt: number): boolean {
  return result.kind === 'transient' && attempt <= MAX_UPLOAD_RETRIES;
}

export interface UploadDeps<T> {
  send: () => Promise<T>;
  /** Deletes the cached file(s). Called exactly once, whatever happens. */
  discard: () => void;
  sleep?: (ms: number) => Promise<void>;
  retryDelayMs?: number;
  /** Return true to stop retrying (screen closed, app backgrounded). */
  isAborted?: () => boolean;
}

export type UploadOutcome<T> =
  | { ok: true; value: T; attempts: number }
  | { ok: false; error: unknown; result: AttemptResult; attempts: number };

const defaultSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/**
 * Send, retrying transient failures up to MAX_UPLOAD_RETRIES times, then always delete the cached
 * file. Never rejects: the outcome says what happened.
 */
export async function uploadThenDiscard<T>(deps: UploadDeps<T>): Promise<UploadOutcome<T>> {
  const sleep = deps.sleep ?? defaultSleep;
  const delay = deps.retryDelayMs ?? RETRY_DELAY_MS;
  let attempt = 0;
  try {
    for (;;) {
      attempt += 1;
      try {
        const value = await deps.send();
        return { ok: true, value, attempts: attempt };
      } catch (error) {
        const result = classifyError(error);
        if (!shouldRetry(result, attempt) || deps.isAborted?.()) {
          return { ok: false, error, result, attempts: attempt };
        }
      }
      await sleep(delay);
      if (deps.isAborted?.()) {
        return { ok: false, error: new Error('aborted'), result: { kind: 'transient' }, attempts: attempt };
      }
    }
  } finally {
    try {
      deps.discard();
    } catch {
      // A failed delete is retried by the next purge (interruption or restart).
    }
  }
}

/** Minimal view of an expo-file-system Directory, so the purge is testable. */
export interface PurgeableDir {
  exists: boolean;
  list(): Array<{ delete(): void }>;
}

/** Delete everything in a cache directory; returns how many entries were deleted. */
export function purgeDirectory(dir: PurgeableDir): number {
  if (!dir.exists) return 0;
  let deleted = 0;
  for (const entry of dir.list()) {
    try {
      entry.delete();
      deleted += 1;
    } catch {
      // Leave it for the next purge.
    }
  }
  return deleted;
}

export type TickResult = 'captured' | 'no_frame' | 'capture_failed' | 'skipped_busy' | 'stopped';

export interface CaptureLoopOptions<F> {
  intervalMs: number;
  maxInFlight: number;
  /** Take one picture and cache it; null when no frame is available. */
  capture: () => Promise<F | null>;
  /** Upload and delete one frame. Must not reject (use uploadThenDiscard). */
  upload: (frame: F) => Promise<void>;
  setTimer?: (fn: () => void, ms: number) => unknown;
  clearTimer?: (handle: unknown) => void;
}

/**
 * Ticks once per interval: captures a frame and starts its upload without waiting for it.
 * A tick is skipped while a capture is running or maxInFlight uploads are pending, so frames
 * never pile up on disk when the network is slow.
 */
export class CaptureLoop<F> {
  private running = false;
  private capturing = false;
  private timer: unknown = null;
  private readonly inFlight = new Set<Promise<void>>();
  private readonly opts: CaptureLoopOptions<F>;

  constructor(opts: CaptureLoopOptions<F>) {
    this.opts = opts;
  }

  get pendingUploads(): number {
    return this.inFlight.size;
  }

  start(): void {
    if (this.running) return;
    this.running = true;
    const set = this.opts.setTimer ?? ((fn: () => void, ms: number) => setInterval(fn, ms));
    this.timer = set(() => {
      void this.tick();
    }, this.opts.intervalMs);
  }

  async tick(): Promise<TickResult> {
    if (!this.running) return 'stopped';
    if (this.capturing || this.inFlight.size >= this.opts.maxInFlight) return 'skipped_busy';
    this.capturing = true;
    let frame: F | null;
    try {
      frame = await this.opts.capture();
    } catch {
      return 'capture_failed';
    } finally {
      this.capturing = false;
    }
    if (frame === null) return 'no_frame';
    const p: Promise<void> = this.opts
      .upload(frame)
      .catch(() => {})
      .finally(() => {
        this.inFlight.delete(p);
      });
    this.inFlight.add(p);
    return 'captured';
  }

  /** Stop ticking and wait for uploads already started (they finish or hit their final retry). */
  async stop(): Promise<void> {
    this.running = false;
    if (this.timer !== null) {
      const clear = this.opts.clearTimer ?? ((h: unknown) => clearInterval(h as ReturnType<typeof setInterval>));
      clear(this.timer);
      this.timer = null;
    }
    await Promise.all([...this.inFlight]);
  }
}

const PRESET_FALLBACKS = ['Medium', 'Low'];

/**
 * Pick a camera picture size small enough to stay under 300 KB: the smallest "WxH" whose long
 * side is at least 640, else the largest smaller one, else an iOS preset, else undefined (default).
 */
export function choosePictureSize(available: string[]): string | undefined {
  const parsed = available
    .map((s) => {
      const m = /^(\d+)x(\d+)$/.exec(s);
      return m ? { s, long: Math.max(Number(m[1]), Number(m[2])) } : null;
    })
    .filter((x): x is { s: string; long: number } => x !== null);
  const bigEnough = parsed.filter((p) => p.long >= 640).sort((a, b) => a.long - b.long);
  if (bigEnough.length > 0) return bigEnough[0].s;
  if (parsed.length > 0) return parsed.sort((a, b) => b.long - a.long)[0].s;
  return PRESET_FALLBACKS.find((p) => available.includes(p));
}

/** UUID v4 for client-generated frame_id (§7.1). Uses crypto.randomUUID when available. */
export function uuidV4(rand: () => number = Math.random): string {
  const c = (globalThis as { crypto?: { randomUUID?: () => string } }).crypto;
  if (rand === Math.random && typeof c?.randomUUID === 'function') return c.randomUUID();
  const digit = (range: number) => Math.min(range - 1, Math.floor(rand() * range));
  let out = '';
  for (let i = 0; i < 32; i += 1) {
    if (i === 12) out += '4';
    else if (i === 16) out += (8 + digit(4)).toString(16);
    else out += digit(16).toString(16);
  }
  return `${out.slice(0, 8)}-${out.slice(8, 12)}-${out.slice(12, 16)}-${out.slice(16, 20)}-${out.slice(20)}`;
}

/** Immutable per-status counter for the capture screen. */
export function tallyStatus<S extends string>(counts: Partial<Record<S, number>>, status: S): Partial<Record<S, number>> {
  return { ...counts, [status]: (counts[status] ?? 0) + 1 } as Partial<Record<S, number>>;
}
