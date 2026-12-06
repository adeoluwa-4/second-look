# app/

Expo phone app (M1-INT-05). Integration owns the shell, camera and setup screens; Ade owns `src/voice/` and the Ask screens. Do not commit `ios/` or `android/`.

Expo SDK 58, runs in **Expo Go** (no development build). Node from `.nvmrc` (22.13+).

## Run

```sh
cd app
npm ci
cp .env.example .env      # optional; defaults are fake mode and the dev-only token
npx expo start            # scan the QR code with the iPhone camera, opens in Expo Go
npm run typecheck          # app + test tsconfig
npm test                   # pure logic tests (node --test, no Expo runtime)
```

`EXPO_PUBLIC_*` values are inlined at bundle time: restart `npx expo start` (with `-c` to clear the cache) after editing `.env`.

## API modes

- `EXPO_PUBLIC_API_MODE=fake` (default): `src/api/fakeClient.ts` returns canned data; no backend needed.
- `EXPO_PUBLIC_API_MODE=real`: `src/api/client.ts` calls `EXPO_PUBLIC_API_URL` with `Authorization: Bearer $EXPO_PUBLIC_DEMO_TOKEN`. From a phone use the deployed backend URL or the laptop's LAN IP, not `localhost`.

The demo token is public (MASTER_SPEC §10); never put a real secret in `.env`.

## Layout

- `src/api/types.ts`: hand-written mirrors of `shared/secondlook_shared/contracts` (update them in any PR that changes the contracts).
- `src/api/`: `ApiClient` interface, HTTP client, fake client, `ApiError` (§7.1 envelope).
- `src/screens/`: Home (backend health), Rooms (create/rename/delete, reference photos), Capture (session start/stop, 1 fps frame upload), Ask placeholder (Text, M2-TXT-05).
- `src/camera/uploadPolicy.ts`: pure capture/upload rules with unit tests in `src/camera/__tests__/`: retry ≤ 2 on network/5xx, no retry on 4xx, cached image always deleted afterwards, at most 2 uploads in flight (a 1 s tick is skipped when busy), picture size choice.
- `src/camera/frameCache.ts`: the two phone cache folders (`secondlook-frames`, `secondlook-references`); purged on app start and when the app is backgrounded or the screen closes (MASTER_SPEC §10).

## Phone cache rules (MASTER_SPEC §10, §11)

| Event | Cached image |
|---|---|
| 202 (any intake status, including `already_received`, `skipped_*`, `dropped_queue_full`) | deleted |
| 4xx (`INVALID_INPUT`, `SESSION_CLOSED`, `PAYLOAD_TOO_LARGE`, ...) | deleted, not retried |
| Network error, timeout or 5xx | same `frame_id` retried up to 2 times, then deleted |
| Frame over 300 KB after capture | deleted, not sent |
| App backgrounded or screen closed | retries stop; whole cache folder deleted; session stopped |
| App start | both cache folders deleted |

Add packages with `npx expo install <pkg>` so versions match the SDK.
