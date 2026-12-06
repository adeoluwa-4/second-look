// Screen reader announcements (MASTER_SPEC NFR-7). accessibilityLiveRegion is read only on
// Android, so on the iPhone the app tells VoiceOver about state changes itself. This file has no
// React Native import so the rules can be tested with `npm test`; announce.ts wires it up.

export type Send = (message: string) => void;

/**
 * Returns a function that passes a message to `send` only on iOS and only when it is not
 * empty. Screens call it from an event (an answer arrived) or from an effect keyed on the
 * message, so a re-render alone never repeats an announcement.
 */
export function createAnnouncer(platform: string, send: Send): (message: string | null | undefined) => void {
  return (message) => {
    if (platform !== 'ios') return; // Android reads the live regions already
    const text = message?.trim();
    if (text) send(text);
  };
}

/**
 * Speaks an Ask answer once. With a screen reader on, VoiceOver reads it (an announcement),
 * and expo-speech stays silent so two voices never talk over each other. With it off, the
 * answer is spoken with expo-speech as before (FR-11).
 */
export function deliverAnswer(
  text: string,
  screenReaderOn: boolean,
  out: { announce: Send; speak: Send },
): void {
  if (screenReaderOn) out.announce(text);
  else out.speak(text);
}

export type CapturePhase = 'idle' | 'starting' | 'capturing' | 'stopping';

/** The capture state line; also what is announced when it changes. */
export function capturePhaseText(phase: CapturePhase, ready: boolean): string {
  switch (phase) {
    case 'idle':
      return ready ? 'Ready to look around.' : 'Starting camera...';
    case 'starting':
      return 'Starting session...';
    case 'capturing':
      return 'Looking around: one photo each second.';
    case 'stopping':
      return 'Finishing the last photos...';
  }
}

/** The reference photo count line; also what is announced after each photo. */
export function photoCountText(taken: number, max: number): string {
  return `${taken} of ${max} photos taken`;
}
