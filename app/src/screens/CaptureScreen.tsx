// Capture session (M2-INT-07, MASTER_SPEC §5.3 B): start a session, send one frame per second
// to POST /vision/frames, stop the session. Every cached frame is deleted after its 202 or 4xx,
// after its final retry, when the app is backgrounded or the screen closes, and on app start.
import { CameraView, useCameraPermissions } from 'expo-camera';
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import type { FrameStatus, SessionStopped } from '../api';
import { api } from '../api';
import { getRemembered, subscribeRemembered } from '../api/fakeMemory';
import { pickSmallPictureSize, takeCachedPicture, useOnInterruption } from '../camera/camera';
import { deleteCached, isTooLarge, purgeCache } from '../camera/frameCache';
import {
  CAPTURE_INTERVAL_MS,
  CaptureLoop,
  MAX_IN_FLIGHT,
  tallyStatus,
  uploadThenDiscard,
  uuidV4,
} from '../camera/uploadPolicy';
import type { ScreenProps } from '../navigation';
import { formatSessionSummary } from '../voice/announce';
import { announceChange } from '../voice/announceNative';
import { resetConversation } from '../voice/conversation';
import {
  CAPTURE_NETWORK_WARNING,
  type CaptureFrameEvent,
  formatActionError,
  INITIAL_NETWORK_WARNING,
  type NetworkWarningState,
  nextNetworkWarningState,
} from './errorText';
import { Body, Button, Card, Eyebrow, MAX_FONT_SCALE, Screen } from './ui';
import { colors } from '../theme';

/** What happened to each frame on the phone: a 202 intake status, or a phone-side outcome. */
type FrameOutcome = FrameStatus | 'rejected' | 'gave_up' | 'too_large';

interface PendingFrame {
  frameId: string;
  capturedAt: string;
  uri: string;
}

type Phase = 'idle' | 'starting' | 'capturing' | 'stopping';

const OUTCOME_LABEL: Record<FrameOutcome, string> = {
  queued: 'queued for analysis',
  running: 'analyzing',
  completed: 'analyzed',
  failed: 'analysis failed',
  expired: 'expired',
  skipped_duplicate: 'skipped (same view)',
  skipped_blurry: 'skipped (blurry)',
  dropped_queue_full: 'dropped (busy)',
  already_received: 'already received',
  rejected: 'rejected by server',
  gave_up: 'not sent (network)',
  too_large: 'too large, not sent',
};

export default function CaptureScreen({ navigation }: ScreenProps<'Capture'>) {
  const [permission, requestPermission] = useCameraPermissions();
  const cameraRef = useRef<CameraView>(null);
  const [ready, setReady] = useState(false);
  const [pictureSize, setPictureSize] = useState<string | undefined>(undefined);
  const [phase, setPhase] = useState<Phase>('idle');
  const [counts, setCounts] = useState<Partial<Record<FrameOutcome, number>>>({});
  const [summary, setSummary] = useState<SessionStopped | null>(null);
  const [error, setError] = useState<string | null>(null);
  const remembered = useSyncExternalStore(subscribeRemembered, getRemembered);
  const [networkWarning, setNetworkWarning] = useState<NetworkWarningState>(INITIAL_NETWORK_WARNING);

  const sessionRef = useRef<string | null>(null);
  const loopRef = useRef<CaptureLoop<PendingFrame> | null>(null);
  const abortedRef = useRef(false);
  const lastStateRef = useRef<string | null>(null);

  const stateLabel =
    phase === 'idle'
      ? ready
        ? 'Ready to look around.'
        : 'Starting camera...'
      : phase === 'starting'
        ? 'Starting session...'
        : phase === 'capturing'
          ? 'Looking around: one photo each second.'
          : 'Finishing the last photos...';

  useEffect(() => {
    if (lastStateRef.current !== null && lastStateRef.current !== stateLabel) {
      announceChange(stateLabel);
    }
    lastStateRef.current = stateLabel;
  }, [stateLabel]);

  useEffect(() => {
    if (error) announceChange(error);
  }, [error]);

  useEffect(() => {
    if (networkWarning.show) announceChange(CAPTURE_NETWORK_WARNING);
  }, [networkWarning.show]);

  useEffect(() => {
    if (summary) announceChange(formatSessionSummary(summary.frames_received, summary.frames_analyzed));
  }, [summary]);

  const record = useCallback((o: FrameOutcome, event?: CaptureFrameEvent) => {
    setCounts((c) => tallyStatus(c, o));
    if (event) setNetworkWarning((w) => nextNetworkWarningState(w, event));
  }, []);

  const onCameraReady = useCallback(async () => {
    setReady(true);
    if (cameraRef.current) setPictureSize(await pickSmallPictureSize(cameraRef.current));
  }, []);

  const capture = useCallback(async (): Promise<PendingFrame | null> => {
    const camera = cameraRef.current;
    if (!camera) return null;
    const frameId = uuidV4();
    const capturedAt = new Date().toISOString();
    const pic = await takeCachedPicture(camera, 'frames', frameId);
    if (!pic) return null;
    if (isTooLarge(pic.size)) {
      deleteCached(pic.uri);
      record('too_large', 'too_large');
      return null;
    }
    return { frameId, capturedAt, uri: pic.uri };
  }, [record]);

  const upload = useCallback(
    async (frame: PendingFrame) => {
      const sessionId = sessionRef.current;
      if (!sessionId) {
        deleteCached(frame.uri);
        return;
      }
      const out = await uploadThenDiscard({
        send: () =>
          api.uploadFrame({
            session_id: sessionId,
            frame_id: frame.frameId,
            captured_at: frame.capturedAt,
            uri: frame.uri,
          }),
        discard: () => deleteCached(frame.uri),
        isAborted: () => abortedRef.current,
      });
      if (out.ok) {
        record(out.value.status, 'accepted');
      } else {
        const outcome = out.result.kind === 'rejected' ? 'rejected' : 'gave_up';
        record(outcome, abortedRef.current ? undefined : outcome);
      }
    },
    [record],
  );

  const start = useCallback(async () => {
    setError(null);
    setSummary(null);
    setCounts({});
    setNetworkWarning(INITIAL_NETWORK_WARNING);
    setPhase('starting');
    abortedRef.current = false;
    try {
      const s = await api.startSession();
      if (abortedRef.current) {
        // Interrupted while the session was starting: close it and stay idle.
        await api.stopSession(s.session_id).catch(() => undefined);
        setPhase('idle');
        return;
      }
      sessionRef.current = s.session_id;
      resetConversation(); // a new capture session starts a new Ask conversation (§7.7)
      const loop = new CaptureLoop<PendingFrame>({
        intervalMs: CAPTURE_INTERVAL_MS,
        maxInFlight: MAX_IN_FLIGHT,
        capture,
        upload,
      });
      loopRef.current = loop;
      loop.start();
      setPhase('capturing');
    } catch (e) {
      sessionRef.current = null;
      setError(formatActionError('Could not start the session', e));
      setPhase('idle');
    }
  }, [capture, upload]);

  const stop = useCallback(async () => {
    setPhase('stopping');
    const loop = loopRef.current;
    loopRef.current = null;
    // Uploads already started finish (or reach their final retry) before the session closes,
    // so they are not turned into 409 SESSION_CLOSED by our own stop.
    await loop?.stop();
    const sessionId = sessionRef.current;
    sessionRef.current = null;
    purgeCache('frames');
    if (sessionId) {
      try {
        setSummary(await api.stopSession(sessionId));
      } catch (e) {
        setError(formatActionError('Could not stop the session', e));
      }
    }
    setPhase('idle');
  }, []);

  // Interruption: stop capturing, give up retries, delete every cached frame, close the session.
  useOnInterruption(() => {
    abortedRef.current = true; // also cancels a session that is still starting
    purgeCache('frames');
    if (!loopRef.current && !sessionRef.current) return;
    const loop = loopRef.current;
    const sessionId = sessionRef.current;
    loopRef.current = null;
    sessionRef.current = null;
    void (async () => {
      await loop?.stop();
      purgeCache('frames');
      if (sessionId) await api.stopSession(sessionId).catch(() => undefined);
    })();
    setPhase('idle');
  });

  if (!permission) {
    return (
      <Screen>
        <Body>Checking camera permission...</Body>
      </Screen>
    );
  }
  if (!permission.granted) {
    return (
      <Screen>
        <Body>SecondLook needs the camera to remember where things are. Photos are sent for analysis and not kept on the phone.</Body>
        {permission.canAskAgain ? (
          <Button label="Allow camera" onPress={() => void requestPermission()} />
        ) : (
          <Body>Camera access is off. Turn it on in Settings, then come back.</Body>
        )}
      </Screen>
    );
  }

  const total = Object.values(counts).reduce<number>((a, b) => a + (b ?? 0), 0);

  return (
    <Screen>
      <View style={styles.preview}>
        <CameraView
          ref={cameraRef}
          style={StyleSheet.absoluteFill}
          facing="back"
          mode="picture"
          animateShutter={false}
          pictureSize={pictureSize}
          onCameraReady={() => void onCameraReady()}
        />
      </View>

      <Text accessibilityRole="header" maxFontSizeMultiplier={MAX_FONT_SCALE} style={styles.state} accessibilityLiveRegion="polite">
        {stateLabel}
      </Text>

      {phase === 'idle' && <Button label="Start capture" onPress={() => void start()} disabled={!ready} />}
      {phase === 'capturing' && <Button label="Stop capture" onPress={() => void stop()} />}
      {/* Ask is pushed on top of Capture, so this screen stays mounted and the session keeps
          running while the person asks (VOICE_AUDIO §2; checked on a phone in M4-ALL-01). */}
      <Button label="Ask" onPress={() => navigation.navigate('Ask')} />

      {networkWarning.show && (
        <View accessibilityLiveRegion="polite">
          <Body>{CAPTURE_NETWORK_WARNING}</Body>
        </View>
      )}

      {api.mode === 'fake' && remembered.length > 0 && (
        <Card tone="accent">
          <Eyebrow>Remembered so far (demo)</Eyebrow>
          <View accessibilityLiveRegion="polite" style={{ gap: 8 }}>
            {remembered.map((r) => (
              <Body key={r.text}>
                {r.room}: {r.text}
              </Body>
            ))}
          </View>
        </Card>
      )}

      {error && (
        <View accessibilityLiveRegion="polite">
          <Body>{error}</Body>
        </View>
      )}

      {total > 0 && (
        <View accessibilityLabel="Frame results">
          <Body>Photos: {total}</Body>
          {(Object.keys(counts) as FrameOutcome[]).map((k) => (
            <Body key={k}>
              {OUTCOME_LABEL[k]}: {counts[k]}
            </Body>
          ))}
        </View>
      )}

      {summary && (
        <View accessibilityLiveRegion="polite">
          <Body>
            {formatSessionSummary(summary.frames_received, summary.frames_analyzed)}
          </Body>
        </View>
      )}
    </Screen>
  );
}

const styles = StyleSheet.create({
  preview: { height: 360, borderRadius: 20, overflow: 'hidden', backgroundColor: '#000' },
  state: { fontSize: 22, fontWeight: '600', color: colors.ink },
});
