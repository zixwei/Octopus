import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/main.dart' show AgentFleetApp, appPrefs, kDefaultPrefs;

// wuse 复核 B1 回归: theme=system 时旧代码在 MaterialApp 之上取
// MediaQuery.of(context), 首帧必抛 FlutterError 且持久化后无法自救。
// 这里真 pump AgentFleetApp (system + 系统浅/深各一遍), 断言不抛错且
// 原生边框通道收到与解析后亮度一致的 setDark。
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const MethodChannel frameChannel = MethodChannel('octopus/window_frame');
  const MethodChannel windowChannel = MethodChannel('window_manager');
  final List<Object?> setDarkCalls = <Object?>[];

  setUp(() {
    setDarkCalls.clear();
    final TestDefaultBinaryMessenger messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(frameChannel, (MethodCall call) async {
      if (call.method == 'setDark') setDarkCalls.add(call.arguments);
      return null;
    });
    messenger.setMockMethodCallHandler(
        windowChannel, (MethodCall call) async => null);
  });

  tearDown(() {
    final TestDefaultBinaryMessenger messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(frameChannel, null);
    messenger.setMockMethodCallHandler(windowChannel, null);
    appPrefs.value = Map<String, dynamic>.of(kDefaultPrefs);
  });

  testWidgets('跟随系统主题不崩, 边框跟解析后亮度走', (WidgetTester tester) async {
    appPrefs.value = Map<String, dynamic>.of(kDefaultPrefs)
      ..['theme'] = 'system';

    tester.platformDispatcher.platformBrightnessTestValue = Brightness.light;
    await tester.pumpWidget(const ProviderScope(child: AgentFleetApp()));
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(setDarkCalls, contains(false));

    // 系统翻成深色: 边框同步翻深, 仍不抛错。
    tester.platformDispatcher.platformBrightnessTestValue = Brightness.dark;
    // 换一份 prefs 触发重建 (真机上系统亮度变化由 WidgetsApp 通知重建)。
    appPrefs.value = Map<String, dynamic>.of(appPrefs.value);
    tester.binding.handlePlatformBrightnessChanged();
    await tester.pump();
    // AnimatedTheme 有 200ms 过渡, 等它走完再断言解析后亮度。
    await tester.pump(const Duration(milliseconds: 300));
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(setDarkCalls.last, isTrue);

    tester.platformDispatcher.clearPlatformBrightnessTestValue();
  });
}
