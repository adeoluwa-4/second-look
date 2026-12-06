// Pure iOS VoiceOver announcement and speech coordination logic (#180, NFR-7).
// Kept free of react-native imports so node --experimental-strip-types tests it directly.

export interface AnnounceRuntime {
  os: string;
  announce: (message: string) => void;
  isScreenReaderEnabled: () => Promise<boolean>;
}

/** Announce state changes on iOS; Android uses accessibilityLiveRegion without duplicates. */
export function announceIos(runtime: AnnounceRuntime, message: string | null | undefined): boolean {
  if (runtime.os !== 'ios' || !message) return false;
  const trimmed = message.trim();
  if (!trimmed) return false;
  runtime.announce(trimmed);
  return true;
}

/**
 * Deliver an Ask answer without overlapping VoiceOver and expo-speech (#180):
 * - When VoiceOver is active on iOS, announce the answer instead of calling expo-speech.
 * - Otherwise speak it via expo-speech (FR-11: shown and spoken).
 */
export async function deliverAnswer(
  runtime: AnnounceRuntime,
  answer: string,
  speakFn: (text: string) => void,
): Promise<'announced' | 'spoken'> {
  if (runtime.os === 'ios') {
    try {
      if (await runtime.isScreenReaderEnabled()) {
        announceIos(runtime, answer);
        return 'announced';
      }
    } catch {
      // Fall back to expo-speech if querying AccessibilityInfo fails.
    }
  }
  speakFn(answer);
  return 'spoken';
}

export function formatHealthStatus(state: 'ok' | 'error', detailOrMessage: string): string {
  return state === 'ok' ? `Backend OK. ${detailOrMessage}` : `Backend unavailable. ${detailOrMessage}`;
}

export function formatSessionSummary(received: number, analyzed: number): string {
  return `Session stopped. Server received ${received} photos, analyzed ${analyzed}.`;
}

export function formatPhotoCount(taken: number, max: number): string {
  return `${taken} of ${max} photos taken`;
}
