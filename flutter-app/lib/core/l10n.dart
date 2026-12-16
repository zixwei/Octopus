import 'package:flutter/foundation.dart';

import 'l10n_en.dart';

/// 界面语言: 'zh-CN' (默认) 或 'en'。与设置 appPrefs['language'] 同步,
/// 切换即时生效 (MaterialApp 监听 appPrefs 重建), 持久化走 PrefsStore。
final ValueNotifier<String> appLanguage = ValueNotifier<String>('zh-CN');

bool get isEnglish => appLanguage.value == 'en';

/// 列表分隔符按语言取: 中文顿号, 英文逗号。join() 里不许写死顿号,
/// 英文模式会夹中文标点 (PR #286 F3-R2)。
String get listSeparator => isEnglish ? ', ' : '、';

/// 缺译清单: 英文模式下字典里没有的中文原文记在这里, 回退显示中文。
/// 测试与缺译清单文档以此为准, 不静默夹中文。
final Set<String> missingTranslations = <String>{};

/// 翻译一条中文 UI 文案。中文模式原样返回; 英文模式查字典,
/// 缺译回退中文并记入 [missingTranslations]。
String tr(String zh) {
  if (!isEnglish) return zh;
  final String? en = kEnglishStrings[zh];
  if (en == null) {
    missingTranslations.add(zh);
    return zh;
  }
  return en;
}

/// 带占位符的文案: 模板里 {0} {1} 依次替换为 args。
/// 例: trf('已连接 · {0}', <Object?>[via])
String trf(String template, List<Object?> args) {
  String out = tr(template);
  for (int i = 0; i < args.length; i++) {
    out = out.replaceAll('{$i}', '${args[i]}');
  }
  return out;
}
