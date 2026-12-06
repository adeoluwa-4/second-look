import { AccessibilityInfo, Platform } from 'react-native';

import { type AnnounceRuntime, announceIos, deliverAnswer } from './announce';
import { speak } from './speak';

const rnRuntime: AnnounceRuntime = {
  os: Platform.OS,
  announce: (message) => AccessibilityInfo.announceForAccessibility(message),
  isScreenReaderEnabled: () => AccessibilityInfo.isScreenReaderEnabled(),
};

export function announceChange(message: string | null | undefined): void {
  announceIos(rnRuntime, message);
}

export function speakOrAnnounceAnswer(answer: string): Promise<'announced' | 'spoken'> {
  return deliverAnswer(rnRuntime, answer, speak);
}
