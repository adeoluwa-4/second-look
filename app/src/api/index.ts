import { config } from '../config';
import type { ApiClient } from './client';
import { HttpApiClient } from './client';
import { FakeApiClient } from './fakeClient';

export { ApiError } from './client';
export type { ApiClient } from './client';
export * from './types';

/** The single client for the app, chosen by EXPO_PUBLIC_API_MODE (default fake). */
export const api: ApiClient =
  config.apiMode === 'real'
    ? new HttpApiClient({ baseUrl: config.apiUrl, token: config.demoToken, timeoutMs: config.requestTimeoutMs })
    : new FakeApiClient();
