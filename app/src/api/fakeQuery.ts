import type { AssistantResponse, Intent, Outcome, QueryText, Source } from './types';

// Stateful fake /assistant/query engine for EXPO_PUBLIC_API_MODE=fake (issue #182, M5-ALL-02).
// Mirrors scripts/seed.py sightings, text/secondlook_text/rules.py, compose.py, and
// shared/secondlook_shared/fixtures/e2e/typed_recall.json so fake mode matches the demo script.

interface SeedEntry {
  key: string;
  item: string;
  detail: string | null;
  attributes: string[];
  room: string | null;
  roomTentative: boolean;
  location: string;
  minutesAgo: number;
}

const DEMO_SEED: readonly SeedEntry[] = [
  {
    key: 'keys',
    item: 'keys',
    detail: 'with a silver ring',
    attributes: ['silver'],
    room: 'Kitchen',
    roomTentative: false,
    location: 'on the counter by the fridge',
    minutesAgo: 25,
  },
  {
    key: 'wallet',
    item: 'wallet',
    detail: 'brown leather',
    attributes: ['brown'],
    room: 'Bedroom',
    roomTentative: false,
    location: 'on the nightstand',
    minutesAgo: 40,
  },
  {
    key: 'glasses-red',
    item: 'glasses',
    detail: 'with red frames',
    attributes: ['red'],
    room: 'Living room',
    roomTentative: false,
    location: 'on the side table',
    minutesAgo: 55,
  },
  {
    key: 'glasses-black',
    item: 'glasses',
    detail: 'with black frames',
    attributes: ['black'],
    room: 'Bedroom',
    roomTentative: true,
    location: 'next to the lamp',
    minutesAgo: 12,
  },
  {
    key: 'remote-black',
    item: 'remote',
    detail: 'black with red power button',
    attributes: ['black'],
    room: 'Living room',
    roomTentative: false,
    location: 'on the couch',
    minutesAgo: 8,
  },
  {
    key: 'remote-silver',
    item: 'remote',
    detail: 'silver',
    attributes: ['silver'],
    room: 'Living room',
    roomTentative: false,
    location: 'on the TV stand',
    minutesAgo: 30,
  },
  {
    key: 'mug',
    item: 'mug',
    detail: 'blue',
    attributes: ['blue'],
    room: 'Kitchen',
    roomTentative: false,
    location: 'in the sink',
    minutesAgo: 50,
  },
  {
    key: 'phone',
    item: 'phone',
    detail: null,
    attributes: [],
    room: null,
    roomTentative: false,
    location: 'on the hallway shelf by the door',
    minutesAgo: 18,
  },
];

const KNOWN_ITEMS = ['keys', 'wallet', 'glasses', 'remote', 'mug', 'phone'] as const;

const ALIASES: Record<string, string> = {
  specs: 'glasses',
  spectacles: 'glasses',
  eyeglasses: 'glasses',
  billfold: 'wallet',
  clicker: 'remote',
  controller: 'remote',
  cellphone: 'phone',
  iphone: 'phone',
  mobile: 'phone',
  cup: 'mug',
};

const DESCRIPTIONS: readonly [RegExp, string][] = [
  [/\b(open|unlock)\w* (the |my )?(front |back )?(door|car|house)/, 'keys'],
  [/\b(read|see) with\b|\bon my (face|nose)\b/, 'glasses'],
  [/\b(my )?(money|cash|cards|credit card|id)\b.*\b(in|with)\b/, 'wallet'],
  [/\b(change|switch)\w* (the )?channels?\b|\b(turn|switch)\w* on the tv\b/, 'remote'],
  [/\bdrink\w* (my )?(coffee|tea)\b/, 'mug'],
  [/\b(call|text)\w* (people|someone|my \w+)\b/, 'phone'],
];

const ATTRIBUTE_WORDS = new Set([
  'red',
  'blue',
  'black',
  'white',
  'green',
  'yellow',
  'brown',
  'grey',
  'gray',
  'silver',
  'gold',
  'pink',
  'purple',
  'orange',
  'cream',
  'navy',
  'dark',
  'light',
  'leather',
  'metal',
  'plastic',
  'wooden',
  'reading',
  'car',
  'house',
  'spare',
  'small',
  'big',
  'old',
  'new',
  'round',
  'square',
]);

const FIND_CUES = /\b(where|find|finding|looking for|look for|lost|misplaced|missing|seen|locate|left|put)\b/;
const HAVE_IT = /\b(found|have|got|grabbed)\b/;
const WHO = /\bwho (is|are)\b|\brecogni[sz]e (this|that|the) (person|man|woman)\b/;
const REJECT =
  /\b(those|these|that|this|they|it|them) (is|are) not (mine|it|them|the right \w+|right)\b|\bnot mine\b|\bnot that one\b|\bwrong (one|ones)\b|\bit is not (here|there)\b|\bthey are not (here|there)\b|\b(?:the )?(?:next|another|other) (?:one|ones|match|matches|result|results)\b|^(?:(?:show|give|get|try|what about) (?:me )?)?(?:the )?(?:next|another)[.!?]*$/;
const CORRECTION = /\b(?:no[ ,]+wait|wait[ ,]+no|i mean)\b/;
const YES = new Set(['yes', 'yeah', 'yep', 'yup', 'correct', 'right', 'sure', 'exactly']);
const NO = new Set(['no', 'nope', 'nah']);
const FILLER = new Set(['um', 'uh', 'oh', 'well', 'okay', 'ok', 'please']);
const NOT_AN_ITEM = new Set([
  'it',
  'them',
  'thing',
  'things',
  'stuff',
  'one',
  'something',
  'anything',
  'way',
  'mind',
  'head',
  'own',
  'door',
  'tv',
  'house',
  'car',
]);

const CONTRACTIONS: readonly [RegExp, string][] = [
  [/where's/g, 'where is'],
  [/what's/g, 'what is'],
  [/who's/g, 'who is'],
  [/it's/g, 'it is'],
  [/that's/g, 'that is'],
  [/they're/g, 'they are'],
  [/can't/g, 'cannot'],
  [/won't/g, 'will not'],
  [/n't\b/g, ' not'],
  [/i'm/g, 'i am'],
  [/i've/g, 'i have'],
  [/i'd/g, 'i would'],
];

const WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
const MONTHS = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December',
];

function normalize(text: string): string {
  let t = text.toLowerCase().replace(/[’‘]/g, "'");
  for (const [pattern, repl] of CONTRACTIONS) {
    t = t.replace(pattern, repl);
  }
  t = t.replace(/cannot/g, 'can not');
  t = t.replace(/[^a-z0-9'.,!?; -]/g, ' ');
  return t.replace(/\s+/g, ' ').trim();
}

function escapeRegex(word: string): string {
  return word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function findWord(clause: string, words: readonly string[]): string | null {
  let bestPos = Infinity;
  let bestWord: string | null = null;
  for (const w of words) {
    const match = new RegExp(`\\b${escapeRegex(w)}\\b`).exec(clause);
    if (match && match.index < bestPos) {
      bestPos = match.index;
      bestWord = w;
    }
  }
  return bestWord;
}

function extractAttributes(clause: string, item: string): string[] {
  const tokens = clause.split(' ').filter(Boolean);
  const itemTokens = item.split(' ').filter(Boolean);
  const n = itemTokens.length;
  for (let i = 0; i <= tokens.length - n; i += 1) {
    if (itemTokens.every((tok, offset) => tokens[i + offset] === tok)) {
      const before: string[] = [];
      for (let j = i - 1; j >= 0 && ATTRIBUTE_WORDS.has(tokens[j]); j -= 1) {
        before.unshift(tokens[j]);
      }
      const rest = tokens.slice(i + n);
      const after = rest[0] === 'with' ? rest.slice(1, 5).filter((w) => ATTRIBUTE_WORDS.has(w)) : [];
      const out: string[] = [];
      for (const a of [...before, ...after]) {
        if (!out.includes(a)) out.push(a);
      }
      return out.slice(0, 3);
    }
  }
  return [];
}

function genericItem(clause: string): string | null {
  const re = /\b(?:my|the|our|his|her|their)\s+([a-z]+)/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(clause)) !== null) {
    const word = m[1];
    if (!NOT_AN_ITEM.has(word) && !ATTRIBUTE_WORDS.has(word)) return word;
  }
  return null;
}

function canonicalItem(word: string): string {
  const w = word.trim().toLowerCase();
  if (w === 'key' || w === 'keys') return 'keys';
  if (w === 'glasses') return 'glasses';
  if (w.endsWith('s') && w.length > 3 && KNOWN_ITEMS.includes(w.slice(0, -1) as (typeof KNOWN_ITEMS)[number])) {
    return w.slice(0, -1);
  }
  return w;
}

function itemForms(known: readonly string[]): string[] {
  const out = new Set<string>(known);
  for (const k of known) {
    if (k === 'keys') out.add('key');
    else if (!k.endsWith('s')) out.add(`${k}s`);
  }
  return [...out].sort((a, b) => b.length - a.length);
}

interface Parsed {
  intent: Intent;
  item: string | null;
  attributes: string[];
  reply: 'yes' | 'no' | null;
  suggestedItem: string | null;
}

function splitClauses(t: string): string[] {
  return t
    .split(/[.,!?;]+|\bbut\b/)
    .map((p) => p.trim())
    .filter(Boolean);
}

function parseUtterance(text: string): Parsed {
  let t = normalize(text);
  const forms = itemForms(KNOWN_ITEMS);

  if (WHO.test(t)) {
    return { intent: 'identify_person', item: null, attributes: [], reply: null, suggestedItem: null };
  }
  if (REJECT.test(t)) {
    return { intent: 'reject_match', item: null, attributes: [], reply: null, suggestedItem: null };
  }

  let reply: 'yes' | 'no' | null = null;
  const words = t
    .split(/[\s.,!?;]+/)
    .filter((w) => w && !FILLER.has(w));
  if (words.length > 0 && (YES.has(words[0]) || NO.has(words[0]))) {
    reply = YES.has(words[0]) ? 'yes' : 'no';
    const fillerGroup = [...FILLER].join('|');
    t = t.replace(new RegExp(`^(?:(?:${fillerGroup})\\W+)*${words[0]}\\b\\W*`), '');
  }

  const clauses = splitClauses(t);
  const cued = clauses.filter((c) => FIND_CUES.test(c)).reverse();
  let candidates = cued.length > 0 ? cued : clauses.filter((c) => !HAVE_IT.test(c)).reverse();

  const corrRe = new RegExp(CORRECTION.source, 'g');
  let lastCorrEnd: number | null = null;
  let corrMatch: RegExpExecArray | null;
  while ((corrMatch = corrRe.exec(t)) !== null) {
    lastCorrEnd = corrMatch.index + corrMatch[0].length;
  }
  if (lastCorrEnd !== null) {
    candidates = [...splitClauses(t.slice(lastCorrEnd)).reverse(), ...candidates];
  }

  for (const c of candidates) {
    const knownHit = findWord(c, forms);
    if (knownHit) {
      return {
        intent: 'find_item',
        item: knownHit,
        attributes: extractAttributes(c, knownHit),
        reply,
        suggestedItem: null,
      };
    }
    const aliasHit = findWord(c, Object.keys(ALIASES));
    if (aliasHit) {
      return {
        intent: 'find_item',
        item: null,
        attributes: extractAttributes(c, aliasHit),
        reply,
        suggestedItem: ALIASES[aliasHit],
      };
    }
    for (const [pattern, target] of DESCRIPTIONS) {
      if (pattern.test(c)) {
        return {
          intent: 'find_item',
          item: null,
          attributes: [],
          reply,
          suggestedItem: target,
        };
      }
    }
    const gen = genericItem(c);
    if (gen) {
      return {
        intent: 'find_item',
        item: gen,
        attributes: extractAttributes(c, gen),
        reply,
        suggestedItem: null,
      };
    }
  }

  if (cued.length > 0) {
    return { intent: 'find_item', item: null, attributes: [], reply, suggestedItem: null };
  }
  return { intent: 'unknown', item: null, attributes: [], reply, suggestedItem: null };
}

function theRoom(name: string): string {
  const trimmed = name.trim();
  return trimmed.toLowerCase().startsWith('the ') ? trimmed : `the ${trimmed}`;
}

export function formatClock(date: Date): string {
  const hour = date.getHours() % 12 || 12;
  const min = date.getMinutes().toString().padStart(2, '0');
  const ampm = date.getHours() < 12 ? 'AM' : 'PM';
  return `${hour}:${min} ${ampm}`;
}

export function formatWhen(seenAt: Date, now: Date): string {
  const seenDay = new Date(seenAt.getFullYear(), seenAt.getMonth(), seenAt.getDate()).getTime();
  const nowDay = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const days = Math.round((nowDay - seenDay) / 86_400_000);
  const clock = formatClock(seenAt);
  if (days <= 0) return `at ${clock}`;
  if (days === 1) return `yesterday at ${clock}`;
  if (days < 7) return `on ${WEEKDAYS[seenAt.getDay()]} at ${clock}`;
  return `on ${MONTHS[seenAt.getMonth()]} ${seenAt.getDate()} at ${clock}`;
}

function formatThing(item: string, detail: string | null): string {
  if (!detail) return item;
  const trimmed = detail.trim();
  const d =
    trimmed.length >= 2 && trimmed[0] === trimmed[0].toUpperCase() && trimmed[1] === trimmed[1].toUpperCase()
      ? trimmed
      : trimmed.slice(0, 1).toLowerCase() + trimmed.slice(1);
  const words = d.split(/\s+/);
  if (words[0] === 'with') return `${item} ${d}`;
  if (` ${d} `.includes(' with ')) return `${item}, ${d},`;
  if (words.length <= 2) return `${d} ${item}`;
  return `${item} with ${d}`;
}

function composeSighting(entry: SeedEntry, seenAt: Date, now: Date): string {
  let where = entry.location;
  if (entry.room && entry.roomTentative) {
    where += `, probably in ${theRoom(entry.room)},`;
  } else if (entry.room) {
    where += ` in ${theRoom(entry.room)}`;
  }
  return `I last saw the ${formatThing(entry.item, entry.detail)} ${where} ${formatWhen(seenAt, now)}.`;
}

interface ActiveSearch {
  item: string;
  attributes: string[];
  candidates: SeedEntry[];
  offeredIndex: number;
}

interface ConversationState {
  pendingItem: string | null;
  activeSearch: ActiveSearch | null;
}

export class FakeAssistant {
  private conversations = new Map<string, ConversationState>();
  private counter = 0;

  private nextId(): string {
    this.counter += 1;
    return `00000000-0000-4000-8000-${this.counter.toString(16).padStart(12, '0')}`;
  }

  private getState(conversationId: string): ConversationState {
    let state = this.conversations.get(conversationId);
    if (!state) {
      state = { pendingItem: null, activeSearch: null };
      this.conversations.set(conversationId, state);
    }
    return state;
  }

  private rankMatches(item: string, attributes: string[]): SeedEntry[] {
    const canon = canonicalItem(item);
    const wanted = attributes.map((a) => a.toLowerCase());
    return DEMO_SEED.filter((entry) => entry.item === canon).sort((a, b) => {
      const aScore = wanted.filter((w) => a.attributes.includes(w)).length;
      const bScore = wanted.filter((w) => b.attributes.includes(w)).length;
      if (aScore !== bScore) return bScore - aScore;
      return a.minutesAgo - b.minutesAgo;
    });
  }

  private buildResponse(
    body: QueryText,
    conversationId: string,
    outcome: Outcome,
    answer: string,
    intent: Intent,
    item: string | null,
    attributes: string[],
    sources: Source[],
    hasMoreMatches: boolean,
  ): AssistantResponse {
    return {
      request_id: this.nextId(),
      conversation_id: conversationId,
      transcript: body.text,
      input_mode: body.input_mode,
      outcome,
      answer,
      intent,
      item,
      attributes,
      sources,
      has_more_matches: hasMoreMatches,
      still_processing: false,
    };
  }

  private answerFromEntry(
    body: QueryText,
    conversationId: string,
    intent: Intent,
    search: ActiveSearch,
    index: number,
    now: Date,
  ): AssistantResponse {
    const entry = search.candidates[index];
    const seenAt = new Date(now.getTime() - entry.minutesAgo * 60_000);
    const hasMore = index + 1 < search.candidates.length;
    const seedNum = (DEMO_SEED.indexOf(entry) + 1).toString(16).padStart(12, '0');
    return this.buildResponse(
      body,
      conversationId,
      'answered',
      composeSighting(entry, seenAt, now),
      intent,
      search.item,
      search.attributes,
      [{ type: 'sighting', id: `00000000-0000-4000-9000-${seedNum}`, seen_at: seenAt.toISOString() }],
      hasMore,
    );
  }

  query(body: QueryText, now: Date = new Date()): AssistantResponse {
    const conversationId = body.conversation_id ?? this.nextId();
    const state = this.getState(conversationId);

    if (body.text.toLowerCase().includes('offline')) {
      return this.buildResponse(
        body,
        conversationId,
        'storage_unavailable',
        "I couldn't check the last sighting right now.",
        'find_item',
        'keys',
        [],
        [],
        false,
      );
    }

    const parsed = parseUtterance(body.text);

    if (parsed.intent === 'identify_person') {
      state.pendingItem = null;
      return this.buildResponse(
        body,
        conversationId,
        'unsupported',
        "Sorry, I can't recognize people yet.",
        'identify_person',
        null,
        [],
        [],
        false,
      );
    }

    if (parsed.intent === 'find_item' && (parsed.item || parsed.suggestedItem)) {
      if (!parsed.item && parsed.suggestedItem) {
        state.pendingItem = parsed.suggestedItem;
        return this.buildResponse(
          body,
          conversationId,
          'needs_clarification',
          `Do you mean ${theRoom(parsed.suggestedItem)}?`,
          'find_item',
          null,
          parsed.attributes,
          [],
          false,
        );
      }

      const item = parsed.item as string;
      state.pendingItem = null;
      const candidates = this.rankMatches(item, parsed.attributes);
      if (candidates.length === 0) {
        state.activeSearch = null;
        return this.buildResponse(
          body,
          conversationId,
          'no_match',
          `I haven't seen ${theRoom(item)} yet.`,
          'find_item',
          item,
          parsed.attributes,
          [],
          false,
        );
      }
      state.activeSearch = {
        item,
        attributes: parsed.attributes,
        candidates,
        offeredIndex: 0,
      };
      return this.answerFromEntry(body, conversationId, 'find_item', state.activeSearch, 0, now);
    }

    if (parsed.reply === 'yes') {
      const target = state.pendingItem;
      state.pendingItem = null;
      if (!target) {
        return this.buildResponse(
          body,
          conversationId,
          'needs_clarification',
          'Which item are you looking for?',
          'unknown',
          null,
          [],
          [],
          false,
        );
      }
      const candidates = this.rankMatches(target, []);
      if (candidates.length === 0) {
        state.activeSearch = null;
        return this.buildResponse(
          body,
          conversationId,
          'no_match',
          `I haven't seen ${theRoom(target)} yet.`,
          'find_item',
          target,
          [],
          [],
          false,
        );
      }
      state.activeSearch = { item: target, attributes: [], candidates, offeredIndex: 0 };
      return this.answerFromEntry(body, conversationId, 'find_item', state.activeSearch, 0, now);
    }

    if (parsed.reply === 'no') {
      state.pendingItem = null;
      return this.buildResponse(
        body,
        conversationId,
        'needs_clarification',
        'Which item are you looking for?',
        'unknown',
        null,
        [],
        [],
        false,
      );
    }

    if (parsed.intent === 'reject_match') {
      state.pendingItem = null;
      const active = state.activeSearch;
      if (!active) {
        return this.buildResponse(
          body,
          conversationId,
          'needs_clarification',
          'Which item are you looking for?',
          'reject_match',
          null,
          [],
          [],
          false,
        );
      }
      const nextIdx = active.offeredIndex + 1;
      if (nextIdx >= active.candidates.length) {
        active.offeredIndex = active.candidates.length;
        return this.buildResponse(
          body,
          conversationId,
          'no_match',
          "I don't have another match.",
          'reject_match',
          active.item,
          active.attributes,
          [],
          false,
        );
      }
      active.offeredIndex = nextIdx;
      return this.answerFromEntry(body, conversationId, 'reject_match', active, nextIdx, now);
    }

    state.pendingItem = null;
    return this.buildResponse(
      body,
      conversationId,
      'needs_clarification',
      'Which item are you looking for?',
      parsed.intent,
      null,
      [],
      [],
      false,
    );
  }
}
