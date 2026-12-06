// Fake mode only: what the pretend vision model "remembers" while you capture. Each analysed
// frame reveals the next item from a fixed script that matches the canned Ask answers
// (fakeQuery.ts DEMO_SEED), so the demo reads as one story. Nothing here looks at the camera.

export type Remembered = { room: string; text: string };

export const NOTICE_SCRIPT: readonly Remembered[] = [
  { room: 'Kitchen', text: 'Keys with a silver ring, on the counter by the fridge' },
  { room: 'Kitchen', text: 'A blue mug, in the sink' },
  { room: 'Living room', text: 'A black remote with a red power button, on the couch' },
  { room: 'Living room', text: 'A silver remote, on the TV stand' },
  { room: 'Living room', text: 'Glasses with red frames, on the side table' },
  { room: 'Bedroom', text: 'A brown leather wallet, on the nightstand' },
];

let remembered: readonly Remembered[] = [];
const listeners = new Set<() => void>();

function emit(): void {
  for (const l of listeners) l();
}

/** The next scripted item, once. Returns null when the whole script has been revealed. */
export function noticeNext(): Remembered | null {
  const next = NOTICE_SCRIPT[remembered.length];
  if (!next) return null;
  remembered = [...remembered, next];
  emit();
  return next;
}

export function getRemembered(): readonly Remembered[] {
  return remembered;
}

export function resetRemembered(): void {
  remembered = [];
  emit();
}

export function subscribeRemembered(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
