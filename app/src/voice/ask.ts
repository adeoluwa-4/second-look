import type { AssistantResponse, QueryText } from '../api/types';

// What the Ask screen sends, and what it does with the question field afterwards (MASTER_SPEC
// §7.3, FR-12). The one-tap reject button and the Search button share this path, so tapping
// "Those aren't mine" is the same request as typing the phrase.

/** The phrase the reject button sends; the parser reads it as `reject_match` (§7.2). */
export const REJECT_MATCH_TEXT = "Those aren't mine.";

/** Dictated and typed text are both sent as `typed` (ADR-0004). */
export function buildQuery(text: string, conversationId: string | null): QueryText {
  return { text, input_mode: 'typed', conversation_id: conversationId };
}

/** The reject button is offered only after an answer that named a place (§13 criterion 4). */
export function canRejectMatch(response: AssistantResponse | null): boolean {
  return response?.outcome === 'answered';
}

/**
 * The question field after a request. `ok` is false when the request failed or the server
 * could not check (storage_unavailable); the messages then say the question is kept.
 * - From the field: cleared on success, kept on failure.
 * - From the reject button: the field is left alone (the user's own words are never lost);
 *   on failure an empty field gets the reject phrase, so "Find my item" retries it.
 */
export function fieldAfterQuery(field: string, sent: string, fromField: boolean, ok: boolean): string {
  if (fromField) return ok ? '' : field;
  if (ok || field.trim()) return field;
  return sent;
}
