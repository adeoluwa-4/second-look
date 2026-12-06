import { NavigationContainer } from '@react-navigation/native';
import { createNativeStackNavigator } from '@react-navigation/native-stack';
import { SafeAreaProvider } from 'react-native-safe-area-context';

import { purgeCache } from './camera/frameCache';
import type { RootStackParamList } from './navigation';
import AskScreen from './screens/AskScreen';
import CaptureScreen from './screens/CaptureScreen';
import HomeScreen from './screens/HomeScreen';
import SetupRoomsScreen from './screens/SetupRoomsScreen';

const Stack = createNativeStackNavigator<RootStackParamList>();

// MASTER_SPEC §10: images left in the phone cache by a crash or a killed app are deleted on start,
// before any screen can capture.
purgeCache();

export default function App() {
  return (
    <SafeAreaProvider>
      <NavigationContainer>
        <Stack.Navigator initialRouteName="Home">
          <Stack.Screen name="Home" component={HomeScreen} options={{ title: 'SecondLook' }} />
          <Stack.Screen name="Rooms" component={SetupRoomsScreen} />
          <Stack.Screen name="Capture" component={CaptureScreen} />
          <Stack.Screen name="Ask" component={AskScreen} />
        </Stack.Navigator>
      </NavigationContainer>
    </SafeAreaProvider>
  );
}
