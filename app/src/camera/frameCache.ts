// Phone-side image cache (MASTER_SPEC §10 "Phone cache"; v1 exception in §14.1: images briefly
// touch disk). Every captured image is moved into one of two app-owned cache folders so it can
// be found and deleted after upload, on interruption and on app restart.
import { Directory, File, Paths } from 'expo-file-system';

import { MAX_FRAME_BYTES, purgeDirectory } from './uploadPolicy';

export type CacheKind = 'frames' | 'references';

const FOLDER: Record<CacheKind, string> = {
  frames: 'secondlook-frames',
  references: 'secondlook-references',
};

function folder(kind: CacheKind): Directory {
  return new Directory(Paths.cache, FOLDER[kind]);
}

/** Best-effort delete of one file by URI; never throws. */
export function deleteCached(uri: string): void {
  try {
    const f = new File(uri);
    if (f.exists) f.delete();
  } catch {
    // The next purge removes it.
  }
}

/**
 * Move a picture the camera just wrote into the app's cache folder as <name>.jpg and return its
 * new URI and size. If the move fails, the original is deleted and the error rethrown.
 */
export function adoptPicture(kind: CacheKind, uri: string, name: string): { uri: string; size: number } {
  const source = new File(uri);
  try {
    const dir = folder(kind);
    if (!dir.exists) dir.create({ intermediates: true });
    const dest = new File(dir, `${name}.jpg`);
    source.moveSync(dest);
    return { uri: dest.uri, size: dest.size };
  } catch (e) {
    deleteCached(uri);
    throw e;
  }
}

/** True when the cached frame is over the §7.1 300 KB limit (the caller deletes it instead of uploading). */
export function isTooLarge(size: number): boolean {
  return size > MAX_FRAME_BYTES;
}

/** Delete every cached image of one kind (interruption) or both (app start). Returns the count. */
export function purgeCache(kind?: CacheKind): number {
  const kinds: CacheKind[] = kind ? [kind] : ['frames', 'references'];
  let total = 0;
  for (const k of kinds) {
    try {
      total += purgeDirectory(folder(k));
    } catch {
      // Ignore: nothing to clean, or the folder is unreadable; retried next start.
    }
  }
  return total;
}
