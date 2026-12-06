import type { ReactNode } from 'react';
import { Pressable, ScrollView, StyleSheet, Text } from 'react-native';
import type { StyleProp, TextStyle } from 'react-native';

// Shared building blocks for the placeholder screens: large text, large touch targets.

/**
 * Cap on the iOS Larger Text scaling (NFR-7). The base text is already 20 pt, so 1.5x (30 pt)
 * stays readable without one word filling a line at the largest accessibility sizes.
 */
export const MAX_FONT_SCALE = 1.5;

export function Screen({ children }: { children: ReactNode }) {
  return <ScrollView contentContainerStyle={styles.screen} keyboardShouldPersistTaps="handled">{children}</ScrollView>;
}

export function Body({ children }: { children: ReactNode }) {
  return (
    <Text style={styles.body} maxFontSizeMultiplier={MAX_FONT_SCALE}>
      {children}
    </Text>
  );
}

/** A heading: VoiceOver says "heading" and the rotor can jump between them. */
export function Title({ children, style }: { children: ReactNode; style?: StyleProp<TextStyle> }) {
  return (
    <Text accessibilityRole="header" style={[styles.title, style]} maxFontSizeMultiplier={MAX_FONT_SCALE}>
      {children}
    </Text>
  );
}

export function Button({ label, onPress, disabled }: { label: string; onPress: () => void; disabled?: boolean }) {
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ disabled: !!disabled }}
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [styles.button, (pressed || disabled) && styles.buttonDim]}
    >
      <Text style={styles.buttonText} maxFontSizeMultiplier={MAX_FONT_SCALE}>
        {label}
      </Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  screen: { padding: 24, gap: 16 },
  body: { fontSize: 20, lineHeight: 28, color: '#1a1a1a' },
  title: { fontSize: 24, fontWeight: '700', color: '#1a1a1a' },
  button: {
    minHeight: 56,
    borderRadius: 12,
    backgroundColor: '#1f4e8c',
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 16,
  },
  buttonDim: { opacity: 0.6 },
  buttonText: { fontSize: 20, fontWeight: '600', color: '#ffffff' },
});
