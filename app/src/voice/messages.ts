import { ApiError } from '../api';

// Fixed wording for failures that have no server answer. The question stays in the field so
// the user can try again (MASTER_SPEC §5.4, §11).

export const EMPTY_QUESTION = 'Type or dictate a question first.';

export function describeAskError(e: unknown): string {
  if (e instanceof ApiError) {
    switch (e.code) {
      case 'STORAGE_UNAVAILABLE':
        return "I couldn't check the last sighting right now. Your question is kept; try again.";
      case 'NETWORK':
      case 'TIMEOUT':
        return "I couldn't reach the server. Your question is kept; try again.";
      case 'MODEL_UNAVAILABLE':
        return 'The assistant is starting up. Your question is kept; try again in a moment.';
      case 'RATE_LIMITED':
        return 'Too many questions right now. Your question is kept; try again in a moment.';
      case 'INVALID_INPUT':
        return 'That question could not be read. Try shorter wording.';
      default:
        return `Something went wrong (${e.code}). Your question is kept; try again.`;
    }
  }
  return 'Something went wrong. Your question is kept; try again.';
}
