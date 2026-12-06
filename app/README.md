# app/

Expo phone app (M1-INT-05). Integration owns the shell, camera and setup screens; Ade owns `src/voice/` and the Ask screens. Do not commit `ios/` or `android/`.

Expo SDK 58, runs in **Expo Go** (no development build). Node from `.nvmrc` (22.13+).

## Run

```sh
cd app
npm ci
cp .env.example .env      # optional; defaults are fake mode and the dev-only token
npx expo start            # scan the QR code with the iPhone camera, opens in Expo Go
npm run typecheck
```

`EXPO_PUBLIC_*` values are inlined at bundle time: restart `npx expo start` (with `-c` to clear the cache) after editing `.env`.

## API modes

- `EXPO_PUBLIC_API_MODE=fake` (default): `src/api/fakeClient.ts` returns canned data; no backend needed.
- `EXPO_PUBLIC_API_MODE=real`: `src/api/client.ts` calls `EXPO_PUBLIC_API_URL` with `Authorization: Bearer $EXPO_PUBLIC_DEMO_TOKEN`. From a phone use the deployed backend URL or the laptop's LAN IP, not `localhost`.

The demo token is public (MASTER_SPEC §10); never put a real secret in `.env`.

## Layout

- `src/api/types.ts`: hand-written mirrors of `shared/secondlook_shared/contracts` (update them in any PR that changes the contracts).
- `src/api/`: `ApiClient` interface, HTTP client, fake client, `ApiError` (§7.1 envelope).
- `src/screens/`: Home (backend health), Rooms and Capture placeholders (M2-INT-07), Ask placeholder (Text, M2-TXT-05).

Add packages with `npx expo install <pkg>` so versions match the SDK.
