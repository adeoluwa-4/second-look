// Camera helpers shared by the room setup and capture screens.
import type { CameraView } from 'expo-camera';
import { useEffect, useRef } from 'react';
import { AppState } from 'react-native';

import type { CacheKind } from './frameCache';
import { adoptPicture } from './frameCache';
import { choosePictureSize } from './uploadPolicy';

export interface CachedPicture {
  uri: string;
  size: number;
}

/** Ask the ready camera for a small picture size (see choosePictureSize); undefined keeps the default. */
export async function pickSmallPictureSize(camera: CameraView): Promise<string | undefined> {
  try {
    return choosePictureSize(await camera.getAvailablePictureSizesAsync());
  } catch {
    return undefined;
  }
}

/**
 * Take one JPEG and move it into the app's cache folder as <name>.jpg. Returns null when the
 * camera gives no picture. No base64, no EXIF, no shutter sound.
 */
export async function takeCachedPicture(camera: CameraView, kind: CacheKind, name: string): Promise<CachedPicture | null> {
  const pic = await camera.takePictureAsync({ quality: 0.5, base64: false, exif: false, shutterSound: false });
  if (!pic?.uri) return null;
  return adoptPicture(kind, pic.uri, name);
}

/**
 * Run `onLeave` when the app goes to the background (interruption, §10) and when the screen
 * unmounts. The latest callback is used, so it may close over current state.
 */
export function useOnInterruption(onLeave: () => void): void {
  const ref = useRef(onLeave);
  ref.current = onLeave;
  useEffect(() => {
    const sub = AppState.addEventListener('change', (state) => {
      if (state === 'background') ref.current();
    });
    return () => {
      sub.remove();
      ref.current();
    };
  }, []);
}
