import type { ReactNode } from 'react';
import type { AccessibilityRole } from 'react-native';
import { Pressable, ScrollView, StyleSheet, Text } from 'react-native';

// Shared building blocks for the placeholder screens: large text, large touch targets.
// Cap Dynamic Type scaling so 20 pt base text and buttons stay legible without clipping (#180).
export const MAX_FONT_SCALE = 1.5;

export function Screen({ children }: { children: ReactNode }) {
  return <ScrollView contentContainerStyle={styles.screen} keyboardShouldPersistTaps="handled">{children}</ScrollView>;
}

export function Body({ children, accessibilityRole }: { children: ReactNode; accessibilityRole?: AccessibilityRole }) {
  return (
    <Text accessibilityRole={accessibilityRole} maxFontSizeMultiplier={MAX_FONT_SCALE} style={styles.body}>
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
      <Text maxFontSizeMultiplier={MAX_FONT_SCALE} style={styles.buttonText}>
        {label}
      </Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  screen: { padding: 24, gap: 16 },
  body: { fontSize: 20, lineHeight: 28, color: '#1a1a1a' },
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
