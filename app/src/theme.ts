import { Platform } from 'react-native';

// Design tokens. Large type and strong contrast: the people using this app need to read it at a glance.
export const colors = {
  paper: '#F4F0E8',
  surface: '#FFFDF8',
  ink: '#17201C',
  inkSoft: '#4B5A52',
  line: '#D9D2C3',
  accent: '#1F5A4A',
  accentPressed: '#17463A',
  accentSoft: '#E3EEE8',
  warn: '#9A3412',
  warnSoft: '#FBEBE0',
  onAccent: '#FFFFFF',
} as const;

export const space = { xs: 4, sm: 8, md: 12, lg: 16, xl: 24, xxl: 32 } as const;
export const radius = { sm: 10, md: 14, lg: 20 } as const;

export const fonts = {
  serif: Platform.select({ ios: 'Georgia', default: 'serif' }) as string,
} as const;

export const type = {
  display: { fontFamily: fonts.serif, fontSize: 40, lineHeight: 46, fontWeight: '700', letterSpacing: -0.5 },
  title: { fontFamily: fonts.serif, fontSize: 30, lineHeight: 36, fontWeight: '700' },
  answer: { fontFamily: fonts.serif, fontSize: 26, lineHeight: 34, fontWeight: '600' },
  body: { fontSize: 20, lineHeight: 29 },
  label: { fontSize: 13, lineHeight: 18, fontWeight: '700', letterSpacing: 1.2 },
} as const;
