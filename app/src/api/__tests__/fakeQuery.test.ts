// Fake-mode assistant query tests against MASTER_SPEC §13.1 demo items and typed_recall.json (#182).
// Run: npm test
import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { FakeAssistant, formatWhen } from '../fakeQuery.ts';

// Local 2026-12-06 10:05 AM so 25 min ago is "at 9:40 AM" and 55 min ago is "at 9:10 AM".
const NOW = new Date(2026, 11, 6, 10, 5, 0, 0);

function ask(assistant: FakeAssistant, text: string, conversationId: string | null = null, now = NOW) {
  return assistant.query({ text, input_mode: 'typed', conversation_id: conversationId }, now);
}

describe('FakeAssistant §13.1 demo items and typed_recall wording', () => {
  it('matches all seeded demo items with composer wording and times', () => {
    const a = new FakeAssistant();
    const cases: readonly [string, string, boolean][] = [
      [
        'Where are my keys?',
        'I last saw the keys with a silver ring on the counter by the fridge in the Kitchen at 9:40 AM.',
        false,
      ],
      [
        "Where's the key?",
        'I last saw the keys with a silver ring on the counter by the fridge in the Kitchen at 9:40 AM.',
        false,
      ],
      [
        'Where is my wallet?',
        'I last saw the brown leather wallet on the nightstand in the Bedroom at 9:25 AM.',
        false,
      ],
      [
        "Where's my phone?",
        'I last saw the phone on the hallway shelf by the door at 9:47 AM.',
        false,
      ],
      [
        'Where is my mug?',
        'I last saw the blue mug in the sink in the Kitchen at 9:15 AM.',
        false,
      ],
      [
        'Where are my glasses?',
        'I last saw the glasses with black frames next to the lamp, probably in the Bedroom, at 9:53 AM.',
        true,
      ],
    ];
    for (const [prompt, expected, more] of cases) {
      const r = ask(a, prompt);
      assert.equal(r.outcome, 'answered', prompt);
      assert.equal(r.answer, expected, prompt);
      assert.equal(r.has_more_matches, more, prompt);
      assert.equal(r.sources.length, 1, prompt);
    }
  });

  it('handles look-alike remotes, two rejections, and exhaustion', () => {
    const a = new FakeAssistant();
    const r1 = ask(a, 'Where is the remote?');
    assert.equal(r1.outcome, 'answered');
    assert.equal(
      r1.answer,
      'I last saw the remote, black with red power button, on the couch in the Living room at 9:57 AM.',
    );
    assert.equal(r1.has_more_matches, true);

    const r2 = ask(a, "Those aren't mine.", r1.conversation_id);
    assert.equal(r2.outcome, 'answered');
    assert.equal(r2.answer, 'I last saw the silver remote on the TV stand in the Living room at 9:35 AM.');
    assert.equal(r2.has_more_matches, false);

    const r3 = ask(a, "Those aren't mine.", r1.conversation_id);
    assert.equal(r3.outcome, 'no_match');
    assert.equal(r3.answer, "I don't have another match.");
    assert.equal(r3.has_more_matches, false);
  });

  it('ranks attribute match first and advances on rejection', () => {
    const a = new FakeAssistant();
    const r1 = ask(a, 'Where are my red glasses?');
    assert.equal(r1.outcome, 'answered');
    assert.equal(r1.answer, 'I last saw the glasses with red frames on the side table in the Living room at 9:10 AM.');
    assert.equal(r1.has_more_matches, true);

    const r2 = ask(a, "That's not it", r1.conversation_id);
    assert.equal(r2.outcome, 'answered');
    assert.equal(
      r2.answer,
      'I last saw the glasses with black frames next to the lamp, probably in the Bedroom, at 9:53 AM.',
    );
    assert.equal(r2.has_more_matches, false);
  });

  it('suggests on alias/description, resolves yes/no, and lets a named item beat no', () => {
    const a = new FakeAssistant();
    const c1 = ask(a, 'Where did I put the thing I drink coffee from?');
    assert.equal(c1.outcome, 'needs_clarification');
    assert.equal(c1.answer, 'Do you mean the mug?');

    const y1 = ask(a, 'Yes', c1.conversation_id);
    assert.equal(y1.outcome, 'answered');
    assert.equal(y1.answer, 'I last saw the blue mug in the sink in the Kitchen at 9:15 AM.');

    // Repeated standalone yes does not re-search the previous suggestion.
    const y2 = ask(a, 'Yes', c1.conversation_id);
    assert.equal(y2.outcome, 'needs_clarification');
    assert.equal(y2.answer, 'Which item are you looking for?');

    const c2 = ask(a, 'Where are my specs?');
    assert.equal(c2.outcome, 'needs_clarification');
    assert.equal(c2.answer, 'Do you mean the glasses?');

    const n2 = ask(a, 'No', c2.conversation_id);
    assert.equal(n2.outcome, 'needs_clarification');
    assert.equal(n2.answer, 'Which item are you looking for?');

    const named = ask(a, 'No, the keys', c2.conversation_id);
    assert.equal(named.outcome, 'answered');
    assert.equal(
      named.answer,
      'I last saw the keys with a silver ring on the counter by the fridge in the Kitchen at 9:40 AM.',
    );
  });

  it('handles reject without search, unknown item, who, and offline', () => {
    const a = new FakeAssistant();
    const rej = ask(a, "Those aren't mine.");
    assert.equal(rej.outcome, 'needs_clarification');
    assert.equal(rej.answer, 'Which item are you looking for?');

    const unk = ask(a, 'Where is my umbrella?');
    assert.equal(unk.outcome, 'no_match');
    assert.equal(unk.answer, "I haven't seen the umbrella yet.");

    const who = ask(a, 'Who is this?');
    assert.equal(who.outcome, 'unsupported');
    assert.equal(who.answer, "Sorry, I can't recognize people yet.");

    const off = ask(a, 'offline test');
    assert.equal(off.outcome, 'storage_unavailable');
    assert.equal(off.answer, "I couldn't check the last sighting right now.");
  });

  it('isolates state per conversation_id and formats yesterday times', () => {
    const a = new FakeAssistant();
    const convA = ask(a, 'Where is the remote?');
    const convB = ask(a, 'Where are my keys?');

    // Rejecting in convB only advances convB (which has 1 match), leaving convA untouched.
    const rejB = ask(a, "Those aren't mine.", convB.conversation_id);
    assert.equal(rejB.outcome, 'no_match');
    assert.equal(rejB.answer, "I don't have another match.");

    const rejA = ask(a, "Those aren't mine.", convA.conversation_id);
    assert.equal(rejA.outcome, 'answered');
    assert.equal(rejA.answer, 'I last saw the silver remote on the TV stand in the Living room at 9:35 AM.');

    const early = new Date(2026, 11, 6, 0, 10, 0, 0);
    const seen = new Date(2026, 11, 5, 23, 45, 0, 0);
    assert.equal(formatWhen(seen, early), 'yesterday at 11:45 PM');
  });
});
