import { useCallback, useEffect, useState } from 'react';
import { ActivityIndicator, StyleSheet, View } from 'react-native';

import { useAnnouncement } from '../a11y/announce';
import { api, ApiError } from '../api';
import { config } from '../config';
import type { ScreenProps } from '../navigation';
import { Body, Button, Screen, Title } from './ui';

type Health = { state: 'loading' } | { state: 'ok'; detail: string } | { state: 'error'; message: string };

function describeError(e: unknown): string {
  if (e instanceof ApiError) {
    const id = e.requestId ? ` (request ${e.requestId})` : '';
    return `${e.code}: ${e.message}${id}`;
  }
  return e instanceof Error ? e.message : String(e);
}

export default function HomeScreen({ navigation }: ScreenProps<'Home'>) {
  const [health, setHealth] = useState<Health>({ state: 'loading' });

  const check = useCallback(async () => {
    setHealth({ state: 'loading' });
    try {
      const h = await api.health();
      if (h.status === 'ok') {
        setHealth({ state: 'ok', detail: `contract ${h.contract_version}, db ${h.db}` });
      } else {
        setHealth({ state: 'error', message: `Backend status: ${h.status}` });
      }
    } catch (e) {
      setHealth({ state: 'error', message: describeError(e) });
    }
  }, []);

  useEffect(() => {
    void check();
  }, [check]);

  // VoiceOver hears the result of each check (NFR-7); Android reads the live region instead.
  useAnnouncement(
    health.state === 'ok'
      ? `Backend OK. ${health.detail}`
      : health.state === 'error'
        ? `Backend unavailable. ${health.message}`
        : null,
  );

  return (
    <Screen>
      <View style={styles.status} accessibilityLiveRegion="polite">
        {health.state === 'loading' && <ActivityIndicator size="large" accessibilityLabel="Checking backend" />}
        {health.state === 'ok' && (
          <>
            <Title style={[styles.headline, styles.ok]}>Backend OK</Title>
            <Body>{health.detail}</Body>
          </>
        )}
        {health.state === 'error' && (
          <>
            <Title style={[styles.headline, styles.bad]}>Backend unavailable</Title>
            <Body>{health.message}</Body>
          </>
        )}
      </View>
      <Body>
        API mode: {api.mode}
        {api.mode === 'real' ? ` (${config.apiUrl})` : ' (canned data, no backend)'}
      </Body>
      <Button label="Check again" onPress={() => void check()} disabled={health.state === 'loading'} />
      <Button label="Rooms" onPress={() => navigation.navigate('Rooms')} />
      <Button label="Capture" onPress={() => navigation.navigate('Capture')} />
      <Button label="Ask" onPress={() => navigation.navigate('Ask')} />
    </Screen>
  );
}

const styles = StyleSheet.create({
  status: { minHeight: 96, justifyContent: 'center', gap: 8 },
  headline: { fontSize: 28 },
  ok: { color: '#1b6e2a' },
  bad: { color: '#a11a1a' },
});
