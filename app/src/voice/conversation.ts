// The Ask conversation id for this app run (MASTER_SPEC §7.7).
//
// The server keeps a pending clarification and the active search per conversation. The id must
// therefore outlive the Ask screen: Capture -> Ask -> back -> Ask has to continue the same
// conversation, or "yes" after "Do you mean the keys?" and "Those aren't mine" lose their state.
// It lives in memory only and is gone when the app restarts.

let current: string | null = null;

export function getConversationId(): string | null {
  return current;
}

export function setConversationId(id: string): void {
  current = id;
}

/** Start a new conversation on the next question (call when a capture session starts). */
export function resetConversation(): void {
  current = null;
}
