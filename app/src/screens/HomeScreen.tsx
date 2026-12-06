import { useCallback, useEffect, useState } from 'react';
import { ActivityIndicator, StyleSheet, Text, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { api, ApiError } from '../api';
import { config } from '../config';
import type { ScreenProps } from '../navigation';
import { colors, fonts, radius, space, type } from '../theme';
import { formatHealthStatus } from '../voice/announce';
import { announceChange } from '../voice/announceNative';
import { ActionRow, Body, Button, Card, Eyebrow, MAX_FONT_SCALE, Mark, Screen } from './ui';

type Health = { state: 'loading' } | { state: 'ok'; detail: string } | { state: 'error'; message: string };

function describeError(e: unknown): string {
  if (e instanceof ApiError) {
    const id = e.requestId ? ` (request ${e.requestId})` : '';
    return `${e.code}: ${e.message}${id}`;
  }
  return e instanceof Error ? e.message : String(e);
}

export default function HomeScreen({ navigation }: ScreenProps<'Home'>) {
  const insets = useSafeAreaInsets();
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

  useEffect(() => {
    if (health.state === 'ok') announceChange(formatHealthStatus('ok', health.detail));
    else if (health.state === 'error') announceChange(formatHealthStatus('error', health.message));
  }, [health]);

  return (
    <View style={{ flex: 1, backgroundColor: colors.paper, paddingTop: insets.top }}>
      <Screen>
        <View style={styles.brand}>
          <Mark size={40} />
          <Text style={styles.wordmark}>SecondLook</Text>
        </View>

        <Card tone={health.state === 'error' ? 'warn' : 'accent'}>
          <View accessibilityLiveRegion="polite" style={styles.status}>
            {health.state === 'loading' && <ActivityIndicator color={colors.accent} accessibilityLabel="Checking backend" />}
            {health.state === 'ok' && <Eyebrow>Ready</Eyebrow>}
            {health.state === 'error' && <Text style={styles.bad}>BACKEND UNAVAILABLE</Text>}
            <Text maxFontSizeMultiplier={MAX_FONT_SCALE} style={styles.statusText}>
              {health.state === 'loading' && 'Checking the backend…'}
              {health.state === 'ok' &&
                (api.mode === 'real' ? `Connected. ${health.detail}` : 'Demo mode. Answers are canned, no backend needed.')}
              {health.state === 'error' && health.message}
            </Text>
          </View>
          {api.mode === 'real' && <Body>{config.apiUrl}</Body>}
          <Button label="Check again" variant="secondary" onPress={() => void check()} disabled={health.state === 'loading'} />
        </Card>

        <View style={styles.actions}>
          <ActionRow title="Rooms" hint="Name each room and add reference photos" onPress={() => navigation.navigate('Rooms')} />
          <ActionRow title="Capture" hint="Look around, and SecondLook remembers" onPress={() => navigation.navigate('Capture')} />
          <ActionRow title="Ask" hint="Where are my keys?" onPress={() => navigation.navigate('Ask')} />
        </View>
      </Screen>
    </View>
  );
}

const styles = StyleSheet.create({
  brand: { flexDirection: 'row', alignItems: 'center', gap: space.md, marginTop: space.sm },
  wordmark: { fontFamily: fonts.serif, fontSize: 30, fontWeight: '700', color: colors.ink, letterSpacing: -0.3 },
  status: { gap: space.xs },
  statusText: { ...type.body, color: colors.ink },
  bad: { ...type.label, color: colors.warn },
  actions: { gap: space.md, marginTop: space.sm, borderRadius: radius.md },
});
