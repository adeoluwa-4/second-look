// App configuration from EXPO_PUBLIC_* env vars (see app/.env.example).
// Expo inlines these at bundle time, so each must be read as a literal
// process.env.EXPO_PUBLIC_X expression.

export type ApiMode = 'fake' | 'real';

function readMode(raw: string | undefined): ApiMode {
  return raw?.trim().toLowerCase() === 'real' ? 'real' : 'fake';
}

export const config = {
  apiMode: readMode(process.env.EXPO_PUBLIC_API_MODE),
  apiUrl: (process.env.EXPO_PUBLIC_API_URL ?? 'http://localhost:8000/api/v1').replace(/\/+$/, ''),
  demoToken: process.env.EXPO_PUBLIC_DEMO_TOKEN ?? 'dev-only',
  requestTimeoutMs: 15000,
} as const;
