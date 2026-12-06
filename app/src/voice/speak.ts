import * as Speech from 'expo-speech';

// Speaks the server's answer unchanged (MASTER_SPEC FR-11, §5.3 step C). Only called after a
// question is submitted. The app records no audio (ADR-0004); this is playback only.

export function speak(text: string): void {
  Speech.stop();
  Speech.speak(text, { language: 'en-US', rate: 0.95 });
}

export function stopSpeaking(): void {
  Speech.stop();
}
