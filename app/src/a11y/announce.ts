import { useEffect, useState } from 'react';
import { AccessibilityInfo, Platform } from 'react-native';

import { createAnnouncer } from './announcer';

// VoiceOver announcements for the iPhone (MASTER_SPEC NFR-7); rules and tests in announcer.ts.
// `queue: true` lets VoiceOver finish what it is saying (for example the button just tapped)
// before reading the announcement, instead of cutting it off.

export const announce = createAnnouncer(Platform.OS, (message) =>
  AccessibilityInfo.announceForAccessibilityWithOptions(message, { queue: true }),
);

/** Announces `message` each time it changes to a non-empty value (iOS only). */
export function useAnnouncement(message: string | null | undefined): void {
  useEffect(() => {
    announce(message);
  }, [message]);
}

/** Whether VoiceOver (or TalkBack) is running; updates when the user turns it on or off. */
export function useScreenReader(): boolean {
  const [on, setOn] = useState(false);
  useEffect(() => {
    let live = true;
    void AccessibilityInfo.isScreenReaderEnabled().then((v) => {
      if (live) setOn(v);
    });
    const sub = AccessibilityInfo.addEventListener('screenReaderChanged', setOn);
    return () => {
      live = false;
      sub.remove();
    };
  }, []);
  return on;
}
