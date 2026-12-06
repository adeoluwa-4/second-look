// Room setup (M2-INT-07, MASTER_SPEC §5.3 A): create, rename and delete rooms; take reference
// photos of a room and upload them in one batch (≤ 20, §7.1); clear a room's references.
// Reference photos follow the same phone cache rule as frames (§10): deleted after the upload's
// 2xx or 4xx, after its final retry, on cancel, when the app is backgrounded, and on app start.
import { CameraView, useCameraPermissions } from 'expo-camera';
import { useCallback, useEffect, useRef, useState } from 'react';
import { StyleSheet, Text, TextInput, View } from 'react-native';

import type { Room } from '../api';
import { api } from '../api';
import { pickSmallPictureSize, takeCachedPicture, useOnInterruption } from '../camera/camera';
import { deleteCached, purgeCache } from '../camera/frameCache';
import { MAX_REFERENCE_BATCH, uploadThenDiscard, uuidV4 } from '../camera/uploadPolicy';
import { formatPhotoCount } from '../voice/announce';
import { announceChange } from '../voice/announceNative';
import { formatActionError, isNotFoundError, isRoomNameTaken, ROOM_NAME_TAKEN_EXPLANATION } from './errorText';
import { Body, Button, MAX_FONT_SCALE, Screen } from './ui';
import { colors } from '../theme';

const NAME_MAX = 60;

export default function SetupRoomsScreen() {
  const [rooms, setRooms] = useState<Room[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [newName, setNewName] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<{ roomId: string; name: string } | null>(null);
  const [shootingRoom, setShootingRoom] = useState<Room | null>(null);
  const hasRoomsRef = useRef(false);

  const refresh = useCallback(async (opts?: { keepMessage?: boolean }) => {
    setLoading(true);
    setLoadError(null);
    if (!opts?.keepMessage) setMessage(null);
    try {
      const list = await api.listRooms();
      hasRoomsRef.current = true;
      setRooms(list);
    } catch (e) {
      const reason = formatActionError('Could not load rooms', e);
      if (!hasRoomsRef.current) {
        setLoadError(reason);
      } else if (opts?.keepMessage) {
        setMessage((prev) => prev ?? reason);
      } else {
        setMessage(reason);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    if (message) announceChange(message);
  }, [message]);

  useEffect(() => {
    if (loadError) announceChange(loadError);
  }, [loadError]);

  const run = useCallback(
    async (label: string, fn: () => Promise<unknown>) => {
      setBusy(true);
      setMessage(null);
      try {
        await fn();
        await refresh({ keepMessage: true });
      } catch (e) {
        setMessage(formatActionError(label, e));
        if (isNotFoundError(e)) {
          setRenaming(null);
          await refresh({ keepMessage: true });
        }
      } finally {
        setBusy(false);
      }
    },
    [refresh],
  );

  if (shootingRoom) {
    return (
      <ReferenceCapture
        room={shootingRoom}
        onDone={(note) => {
          setShootingRoom(null);
          setMessage(note);
          void refresh({ keepMessage: note !== null });
        }}
      />
    );
  }

  const trimmed = newName.trim();

  return (
    <Screen>
      <Body>Name each room, then take 8 to 20 photos of it from different spots so SecondLook can recognize it.</Body>
      <TextInput
        style={styles.input}
        value={newName}
        onChangeText={setNewName}
        placeholder="Room name, e.g. Kitchen"
        maxLength={NAME_MAX}
        accessibilityLabel="New room name"
        returnKeyType="done"
      />
      <Button
        label="Add room"
        disabled={busy || trimmed.length === 0}
        onPress={() => {
          if (isRoomNameTaken(rooms, trimmed)) {
            setMessage(`Could not add the room. ${ROOM_NAME_TAKEN_EXPLANATION.text}`);
            return;
          }
          void run('Could not add the room', async () => {
            await api.createRoom({ name: trimmed });
            setNewName('');
          });
        }}
      />

      {message && (
        <View accessibilityLiveRegion="polite">
          <Body>{message}</Body>
        </View>
      )}
      {rooms === null && loading && <Body>Loading rooms...</Body>}
      {rooms === null && !loading && loadError && (
        <View accessibilityLiveRegion="polite">
          <Body>{loadError}</Body>
          <Button label="Try again" disabled={busy} onPress={() => void refresh()} />
        </View>
      )}
      {rooms?.length === 0 && <Body>No rooms yet.</Body>}

      {rooms?.map((room) => (
        <View key={room.room_id} style={styles.card}>
          {renaming?.roomId === room.room_id ? (
            <>
              <TextInput
                style={styles.input}
                value={renaming.name}
                onChangeText={(name) => setRenaming({ roomId: room.room_id, name })}
                maxLength={NAME_MAX}
                accessibilityLabel={`New name for ${room.name}`}
              />
              <Button
                label="Save name"
                disabled={busy || renaming.name.trim().length === 0}
                onPress={() => {
                  if (isRoomNameTaken(rooms, renaming.name, room.room_id)) {
                    setMessage(`Could not rename the room. ${ROOM_NAME_TAKEN_EXPLANATION.text}`);
                    return;
                  }
                  void run('Could not rename the room', async () => {
                    await api.renameRoom(room.room_id, { name: renaming.name.trim() });
                    setRenaming(null);
                  });
                }}
              />
              <Button label="Cancel" onPress={() => setRenaming(null)} />
            </>
          ) : (
            <>
              <Text accessibilityRole="header" maxFontSizeMultiplier={MAX_FONT_SCALE} style={styles.roomName}>
                {room.name}
              </Text>
              <Body>
                {room.reference_count === 0 ? 'No photos yet' : `${room.reference_count} reference photos`}
              </Body>
              <Button label="Take photos" disabled={busy} onPress={() => setShootingRoom(room)} />
              <Button label="Rename" disabled={busy} onPress={() => setRenaming({ roomId: room.room_id, name: room.name })} />
              {room.reference_count > 0 && (
                <Button
                  label="Clear photos"
                  disabled={busy}
                  onPress={() => void run('Could not clear photos', () => api.clearReferenceFrames(room.room_id))}
                />
              )}
              <Button
                label="Delete room"
                disabled={busy}
                onPress={() => void run('Could not delete the room', () => api.deleteRoom(room.room_id))}
              />
            </>
          )}
        </View>
      ))}
    </Screen>
  );
}

function ReferenceCapture({ room, onDone }: { room: Room; onDone: (note: string | null) => void }) {
  const [permission, requestPermission] = useCameraPermissions();
  const cameraRef = useRef<CameraView>(null);
  const [ready, setReady] = useState(false);
  const [pictureSize, setPictureSize] = useState<string | undefined>(undefined);
  const [uris, setUris] = useState<string[]>([]);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const urisRef = useRef<string[]>([]);
  urisRef.current = uris;
  const abortedRef = useRef(false);
  const prevCountRef = useRef<number | null>(null);

  useEffect(() => {
    if (prevCountRef.current !== null && prevCountRef.current !== uris.length) {
      announceChange(formatPhotoCount(uris.length, MAX_REFERENCE_BATCH));
    }
    prevCountRef.current = uris.length;
  }, [uris.length]);

  useEffect(() => {
    if (error) announceChange(error);
  }, [error]);

  const discardAll = useCallback(() => {
    urisRef.current.forEach(deleteCached);
    setUris([]);
  }, []);

  // Backgrounded or closed: drop every unsent reference photo.
  useOnInterruption(() => {
    abortedRef.current = true;
    urisRef.current.forEach(deleteCached);
    purgeCache('references');
    setUris([]);
  });

  const shoot = useCallback(async () => {
    if (!cameraRef.current || urisRef.current.length >= MAX_REFERENCE_BATCH) return;
    setWorking(true);
    setError(null);
    try {
      const pic = await takeCachedPicture(cameraRef.current, 'references', uuidV4());
      if (pic) setUris((u) => [...u, pic.uri]);
    } catch (e) {
      setError(formatActionError('Could not take the photo', e));
    } finally {
      setWorking(false);
    }
  }, []);

  const send = useCallback(async () => {
    const batch = urisRef.current;
    if (batch.length === 0) return;
    setWorking(true);
    setError(null);
    abortedRef.current = false;
    const out = await uploadThenDiscard({
      send: () => api.uploadReferenceFrames(room.room_id, batch),
      discard: () => batch.forEach(deleteCached),
      isAborted: () => abortedRef.current,
    });
    setUris([]);
    setWorking(false);
    if (out.ok) {
      onDone(`${room.name}: added ${out.value.added ?? batch.length}, now ${out.value.reference_count} photos.`);
    } else if (isNotFoundError(out.error)) {
      onDone(formatActionError('Upload failed and photos were deleted', out.error));
    } else {
      setError(formatActionError('Upload failed and photos were deleted', out.error));
    }
  }, [room, onDone]);

  if (!permission) return <Screen><Body>Checking camera permission...</Body></Screen>;
  if (!permission.granted) {
    return (
      <Screen>
        <Body>Reference photos need the camera.</Body>
        {permission.canAskAgain ? (
          <Button label="Allow camera" onPress={() => void requestPermission()} />
        ) : (
          <Body>Camera access is off. Turn it on in Settings, then come back.</Body>
        )}
        <Button label="Back to rooms" onPress={() => onDone(null)} />
      </Screen>
    );
  }

  return (
    <Screen>
      <Text accessibilityRole="header" maxFontSizeMultiplier={MAX_FONT_SCALE} style={styles.roomName}>
        Photos of {room.name}
      </Text>
      <View style={styles.preview}>
        <CameraView
          ref={cameraRef}
          style={StyleSheet.absoluteFill}
          facing="back"
          mode="picture"
          pictureSize={pictureSize}
          onCameraReady={() => {
            setReady(true);
            if (cameraRef.current) void pickSmallPictureSize(cameraRef.current).then(setPictureSize);
          }}
        />
      </View>
      <Text maxFontSizeMultiplier={MAX_FONT_SCALE} style={styles.count} accessibilityLiveRegion="polite">
        {formatPhotoCount(uris.length, MAX_REFERENCE_BATCH)}
      </Text>
      <Button
        label="Take photo"
        disabled={!ready || working || uris.length >= MAX_REFERENCE_BATCH}
        onPress={() => void shoot()}
      />
      <Button
        label={`Upload ${uris.length} photos`}
        disabled={working || uris.length === 0}
        onPress={() => void send()}
      />
      <Button
        label="Cancel"
        disabled={working}
        onPress={() => {
          discardAll();
          onDone(null);
        }}
      />
      {error && (
        <View accessibilityLiveRegion="polite">
          <Body>{error}</Body>
        </View>
      )}
    </Screen>
  );
}

const styles = StyleSheet.create({
  input: {
    minHeight: 56,
    borderWidth: 1,
    borderColor: '#888',
    borderRadius: 12,
    paddingHorizontal: 16,
    fontSize: 20,
    color: colors.ink,
  },
  card: { gap: 12, padding: 16, borderRadius: 12, backgroundColor: colors.surface, borderWidth: 1, borderColor: colors.line },
  count: { fontSize: 20, lineHeight: 28, color: colors.ink },
  roomName: { fontSize: 24, fontWeight: '700', color: colors.ink },
  preview: { height: 320, borderRadius: 20, overflow: 'hidden', backgroundColor: '#000' },
});
