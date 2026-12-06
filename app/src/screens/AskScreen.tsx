import type React from 'react';
import { useEffect, useRef, useState } from 'react';
import { Keyboard, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';

import { deliverAnswer } from '../a11y/announcer';
import { announce, useScreenReader } from '../a11y/announce';
import { api } from '../api';
import type { AssistantResponse } from '../api';
import { getConversationId, setConversationId } from '../voice/conversation';
import { describeAskError, EMPTY_QUESTION } from '../voice/messages';
import { speak, stopSpeaking } from '../voice/speak';
import { Body, Button, MAX_FONT_SCALE } from './ui';

// Ask screen (M2-TXT-05, Text). The mic button focuses the field; the user taps the iPhone
// keyboard microphone to dictate, or types. Nothing is sent until Search is pressed, because
// the app cannot tell when dictation has finished (ADR-0004). Dictated and typed text are both
// sent with input_mode "typed".

const MAX_QUESTION = 500; // QueryText.text max length (§7.3)

export default function AskScreen() {
  const field = useRef<React.ComponentRef<typeof TextInput>>(null);
  const mounted = useRef(false);
  const submitting = useRef(false);
  const [question, setQuestion] = useState('');
  const [busy, setBusy] = useState(false);
  const [response, setResponse] = useState<AssistantResponse | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const screenReaderOn = useScreenReader();

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      stopSpeaking();
    };
  }, []);

  async function submit() {
    const text = question.trim();
    if (!text) {
      setProblem(EMPTY_QUESTION); // never submit an empty question
      announce(EMPTY_QUESTION);
      return;
    }
    if (submitting.current) return;
    submitting.current = true;
    Keyboard.dismiss();
    stopSpeaking();
    setBusy(true);
    setProblem(null);
    try {
      const r = await api.query({
        text,
        input_mode: 'typed',
        conversation_id: getConversationId(),
      });
      setConversationId(r.conversation_id); // kept even if the screen was left meanwhile
      if (!mounted.current) return;
      setResponse(r);
      if (r.outcome !== 'storage_unavailable') setQuestion('');
      // The same text that is shown; read by VoiceOver when it is on, else by expo-speech.
      deliverAnswer(r.answer, screenReaderOn, { announce, speak });
    } catch (e) {
      if (mounted.current) {
        const message = describeAskError(e);
        setProblem(message);
        announce(message);
      }
    } finally {
      submitting.current = false;
      if (mounted.current) setBusy(false);
    }
  }

  return (
    <ScrollView
      contentContainerStyle={styles.page}
      keyboardShouldPersistTaps="handled"
      automaticallyAdjustKeyboardInsets
    >
      <Body>Type a question or use the iPhone keyboard microphone.</Body>

      <Pressable
        accessibilityRole="button"
        accessibilityLabel="Open the keyboard to dictate a question"
        style={styles.mic}
        onPress={() => field.current?.focus()}
      >
        <Text style={styles.micLabel} maxFontSizeMultiplier={MAX_FONT_SCALE}>🎙  Open keyboard</Text>
      </Pressable>

      <TextInput
        ref={field}
        accessibilityLabel="Your question"
        placeholder="Where are my keys?"
        placeholderTextColor="#647269"
        style={styles.field}
        maxFontSizeMultiplier={MAX_FONT_SCALE}
        value={question}
        onChangeText={(t) => {
          setQuestion(t);
          if (problem === EMPTY_QUESTION) setProblem(null);
        }}
        editable={!busy}
        maxLength={MAX_QUESTION}
        multiline
        returnKeyType="search"
        blurOnSubmit
        onSubmitEditing={() => void submit()}
      />

      <Button label={busy ? 'Looking…' : 'Find my item'} onPress={() => void submit()} disabled={busy} />

      {problem && (
        <View accessibilityLiveRegion="polite" style={styles.problem}>
          <Text style={styles.problemText} maxFontSizeMultiplier={MAX_FONT_SCALE}>{problem}</Text>
        </View>
      )}

      {response && !problem && (
        <View accessibilityLiveRegion="polite" style={styles.answerBox}>
          <Text style={styles.asked} maxFontSizeMultiplier={MAX_FONT_SCALE}>You asked: {response.transcript}</Text>
          <Text style={styles.answer} maxFontSizeMultiplier={MAX_FONT_SCALE}>{response.answer}</Text>
          {response.outcome === 'needs_clarification' && (
            <Body>Answer yes or no, or say which item you mean.</Body>
          )}
          <View style={styles.row}>
            <View style={styles.rowItem}>
              <Button label="Say it again" onPress={() => deliverAnswer(response.answer, screenReaderOn, { announce, speak })} />
            </View>
            <View style={styles.rowItem}>
              <Button label="Stop" onPress={stopSpeaking} />
            </View>
          </View>
        </View>
      )}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { padding: 24, gap: 16 },
  mic: {
    minHeight: 72,
    borderRadius: 16,
    backgroundColor: '#1b6e2a',
    alignItems: 'center',
    justifyContent: 'center',
  },
  micLabel: { fontSize: 24, fontWeight: '700', color: '#ffffff' },
  field: {
    minHeight: 72,
    borderWidth: 2,
    borderColor: '#1f4e8c',
    borderRadius: 12,
    padding: 14,
    fontSize: 22,
    color: '#1a1a1a',
    backgroundColor: '#ffffff',
  },
  problem: { borderRadius: 12, padding: 16, backgroundColor: '#fbe9e9' },
  problemText: { fontSize: 20, lineHeight: 28, color: '#a11a1a' },
  answerBox: { borderRadius: 12, padding: 16, gap: 12, backgroundColor: '#eaf3ec' },
  asked: { fontSize: 16, color: '#3a4a40' },
  answer: { fontSize: 26, lineHeight: 34, fontWeight: '600', color: '#1a1a1a' },
  row: { flexDirection: 'row', gap: 12 },
  rowItem: { flex: 1 },
});
