import type { ReactNode } from 'react';
import type { AccessibilityRole } from 'react-native';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { colors, radius, space, type } from '../theme';

// Shared building blocks: large text, large touch targets, one accent colour.

// Cap Dynamic Type scaling so 20 pt base text and buttons stay legible without clipping (#180).
export const MAX_FONT_SCALE = 1.5;

export function Screen({ children }: { children: ReactNode }) {
  return (
    <ScrollView
      style={styles.scroll}
      contentContainerStyle={styles.screen}
      keyboardShouldPersistTaps="handled"
      contentInsetAdjustmentBehavior="automatic"
    >
      {children}
    </ScrollView>
  );
}

export function Body({ children, accessibilityRole }: { children: ReactNode; accessibilityRole?: AccessibilityRole }) {
  return (
    <Text accessibilityRole={accessibilityRole} maxFontSizeMultiplier={MAX_FONT_SCALE} style={styles.body}>
      {children}
    </Text>
  );
}

export function Eyebrow({ children }: { children: ReactNode }) {
  return <Text style={styles.eyebrow}>{String(children).toUpperCase()}</Text>;
}

export function Title({ children }: { children: ReactNode }) {
  return (
    <Text accessibilityRole="header" style={styles.title}>
      {children}
    </Text>
  );
}

export function Card({ children, tone = 'plain' }: { children: ReactNode; tone?: 'plain' | 'accent' | 'warn' }) {
  return <View style={[styles.card, tone === 'accent' && styles.cardAccent, tone === 'warn' && styles.cardWarn]}>{children}</View>;
}

type Variant = 'primary' | 'secondary' | 'quiet';

export function Button({
  label,
  onPress,
  disabled,
  variant = 'primary',
}: {
  label: string;
  onPress: () => void;
  disabled?: boolean;
  variant?: Variant;
}) {
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ disabled: !!disabled }}
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [
        styles.button,
        variant === 'primary' && styles.buttonPrimary,
        variant === 'secondary' && styles.buttonSecondary,
        variant === 'quiet' && styles.buttonQuiet,
        pressed && !disabled && { transform: [{ scale: 0.97 }], opacity: 0.92 },
        disabled && styles.buttonDim,
      ]}
    >
      <Text
        maxFontSizeMultiplier={MAX_FONT_SCALE}
        style={[
          styles.buttonText,
          variant === 'primary' ? { color: colors.onAccent } : { color: colors.accent },
        ]}
      >
        {label}
      </Text>
    </Pressable>
  );
}

/** A large tappable row for the main actions: a title, one line of help, and a chevron. */
export function ActionRow({ title, hint, onPress }: { title: string; hint: string; onPress: () => void }) {
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={`${title}. ${hint}`}
      onPress={onPress}
      style={({ pressed }) => [styles.row, pressed && { transform: [{ scale: 0.98 }], backgroundColor: colors.accentSoft }]}
    >
      <View style={styles.rowText}>
        <Text style={styles.rowTitle}>{title}</Text>
        <Text style={styles.rowHint}>{hint}</Text>
      </View>
      <Text style={styles.chevron} accessibilityElementsHidden importantForAccessibility="no">
        ›
      </Text>
    </Pressable>
  );
}

/** The SecondLook mark: a ring with a smaller ring offset inside it, a second look. */
export function Mark({ size = 56 }: { size?: number }) {
  const inner = size * 0.46;
  return (
    <View
      accessibilityElementsHidden
      importantForAccessibility="no"
      style={{
        width: size,
        height: size,
        borderRadius: size / 2,
        borderWidth: Math.max(3, size * 0.09),
        borderColor: colors.accent,
        alignItems: 'center',
        justifyContent: 'center',
      }}
    >
      <View
        style={{
          width: inner,
          height: inner,
          borderRadius: inner / 2,
          backgroundColor: colors.accent,
          transform: [{ translateX: size * 0.07 }, { translateY: -size * 0.04 }],
        }}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  scroll: { backgroundColor: colors.paper },
  screen: { padding: space.xl, gap: space.lg },
  body: { ...type.body, color: colors.ink },
  eyebrow: { ...type.label, color: colors.accent },
  title: { ...type.title, color: colors.ink },
  card: {
    borderRadius: radius.md,
    padding: space.lg,
    gap: space.md,
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
  },
  cardAccent: { backgroundColor: colors.accentSoft, borderColor: colors.accentSoft },
  cardWarn: { backgroundColor: colors.warnSoft, borderColor: colors.warnSoft },
  button: {
    minHeight: 56,
    borderRadius: radius.md,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: space.lg,
  },
  buttonPrimary: { backgroundColor: colors.accent },
  buttonSecondary: { backgroundColor: colors.surface, borderWidth: 1.5, borderColor: colors.accent },
  buttonQuiet: { backgroundColor: 'transparent' },
  buttonDim: { opacity: 0.45 },
  buttonText: { fontSize: 19, fontWeight: '600' },
  row: {
    minHeight: 84,
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: space.lg,
    paddingVertical: space.md,
    borderRadius: radius.md,
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
  },
  rowText: { flex: 1, gap: 2 },
  rowTitle: { fontSize: 22, fontWeight: '700', color: colors.ink },
  rowHint: { fontSize: 16, lineHeight: 22, color: colors.inkSoft },
  chevron: { fontSize: 32, color: colors.accent, marginLeft: space.md },
});
