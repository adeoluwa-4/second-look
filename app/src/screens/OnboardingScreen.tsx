import { useEffect, useRef, useState } from 'react';
import { Animated, Easing, Pressable, StyleSheet, Text, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import type { ScreenProps } from '../navigation';
import { colors, radius, space, type } from '../theme';
import { Button, Mark } from './ui';

// First screen: what SecondLook is, in three short steps. Copy only says what the app does.
const STEPS = [
  {
    eyebrow: 'Welcome',
    title: 'SecondLook',
    body: 'Remember where you put things. Look around, and ask later.',
  },
  {
    eyebrow: 'Show it around',
    title: 'Look around a room',
    body: 'Point the camera while you walk through. Photos are sent for analysis and not kept on the phone.',
  },
  {
    eyebrow: 'Just ask',
    title: 'Where are my keys?',
    body: 'Type or dictate a question. The answer is shown and read aloud. If it is not yours, tap "Those aren\'t mine" for the next one.',
  },
] as const;

const EASE_OUT = Easing.bezier(0.23, 1, 0.32, 1);

export default function OnboardingScreen({ navigation }: ScreenProps<'Onboarding'>) {
  const insets = useSafeAreaInsets();
  const [step, setStep] = useState(0);
  const enter = useRef(new Animated.Value(0)).current;
  const last = step === STEPS.length - 1;
  const s = STEPS[step];

  useEffect(() => {
    enter.setValue(0);
    Animated.timing(enter, { toValue: 1, duration: 240, easing: EASE_OUT, useNativeDriver: true }).start();
  }, [step, enter]);

  const go = () => navigation.replace('Home');

  return (
    <View style={[styles.page, { paddingTop: insets.top + space.xl, paddingBottom: insets.bottom + space.xl }]}>
      <View style={styles.top}>
        <Pressable accessibilityRole="button" accessibilityLabel="Skip introduction" onPress={go} hitSlop={12}>
          <Text style={styles.skip}>{last ? '' : 'Skip'}</Text>
        </Pressable>
      </View>

      <Animated.View
        style={[
          styles.content,
          { opacity: enter, transform: [{ translateY: enter.interpolate({ inputRange: [0, 1], outputRange: [12, 0] }) }] },
        ]}
        accessibilityLiveRegion="polite"
      >
        <Mark size={step === 0 ? 96 : 56} />
        <Text style={styles.eyebrow}>{s.eyebrow.toUpperCase()}</Text>
        <Text accessibilityRole="header" style={step === 0 ? styles.display : styles.title}>
          {s.title}
        </Text>
        <Text style={styles.body}>{s.body}</Text>
      </Animated.View>

      <View style={styles.bottom}>
        <View style={styles.dots} accessibilityElementsHidden importantForAccessibility="no">
          {STEPS.map((_, i) => (
            <View key={i} style={[styles.dot, i === step && styles.dotOn]} />
          ))}
        </View>
        <Button label={last ? 'Get started' : 'Next'} onPress={() => (last ? go() : setStep(step + 1))} />
        {step > 0 && <Button label="Back" variant="quiet" onPress={() => setStep(step - 1)} />}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  page: { flex: 1, backgroundColor: colors.paper, paddingHorizontal: space.xl },
  top: { height: 32, alignItems: 'flex-end' },
  skip: { fontSize: 18, fontWeight: '600', color: colors.inkSoft },
  content: { flex: 1, justifyContent: 'center', gap: space.lg },
  eyebrow: { ...type.label, color: colors.accent, marginTop: space.md },
  display: { ...type.display, color: colors.ink },
  title: { ...type.title, color: colors.ink },
  body: { ...type.body, color: colors.inkSoft },
  bottom: { gap: space.sm },
  dots: { flexDirection: 'row', gap: space.sm, marginBottom: space.md },
  dot: { width: 8, height: 8, borderRadius: radius.sm, backgroundColor: colors.line },
  dotOn: { width: 24, backgroundColor: colors.accent },
});
