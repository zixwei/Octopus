import 'dart:convert';

import 'l10n.dart';

/// 卡4 (#m3anys 段B): 成员官方额度/重置紧凑显示 (纯逻辑, 可单测)。
///
/// 唯一数据源是 #303 的 GET /dispatch/quota snapshots[] (官方/授权
/// 接口同步结果); 本层只读展示, 不调用任何 provider, 不嗅探不逆向,
/// 不做合并额度/自动切号。#303 合入前旧 Hub 无此接口, 调用方失败
/// 时保持无显示 (见 agents_page _refreshDispatchQuota)。
///
/// 显示口径 (段A 帖 #mpoeoc 契约 + Nexus 二读校准):
/// - 每账号一行, 多账号不合并、不求和、不暗示跨账号挪用。
/// - 只有 fresh/exhausted 显示数字; stale/degraded/unknown 一律
///   显示未知不显数字 (防过期数字误导派活判断), stale 另显数据年龄。
/// - 字段逐个判缺: ratio/remaining/limit/unit/reset_at/source 任一
///   缺失或不可解析, 该字段显示未知, 不估算不编数。
/// - degraded/error 在规范化层判定 (wuse #331 B1.1/M2): degraded
///   仅 false/"false"/0/"0"/null/缺失/空串为未降级, 其余任何形状
///   一律降级; error 仅 false/null/空串/纯空白为无错误, 其余降级。
/// - remaining>limit、ratio 与 remaining/limit 差 >0.01、exhausted
///   但 remaining>0 或 (无 remaining 且 ratio>0.01)、金额 >1e15
///   (#303 MAX_AMOUNT) 与 #303 _view 同口径视为不一致, 降级。
/// - 状态按金额权威派生 (B2.1, 对齐 #303 effective_ratio):
///   remaining==0 -> exhausted 且百分比 0; remaining>0 无 limit
///   且 ratio==0 -> 百分比未知; fresh/exhausted 且 ratio 与
///   remaining 均缺 -> unknown; stale 不升格, 保持清数字。
/// - last_remaining_ratio 不显示 (过期比例不渲染, 只用 remaining_ratio)。
/// - 任一文本字段 secret-shaped 整行降级并脱敏 (B1.3), 显示层
///   永不回显凭据形状的值; 强形清单对齐 #303, 合法长引用照显 (B2.3)。

enum QuotaDisplayStatus { fresh, exhausted, stale, degraded, unknown }

class QuotaSnapshotView {
  const QuotaSnapshotView({
    required this.agentId,
    required this.accountRef,
    required this.provider,
    required this.source,
    required this.status,
    required this.ratio,
    required this.remaining,
    required this.limit,
    required this.unit,
    required this.resetAt,
    required this.ageHours,
  });

  final String agentId;

  /// 账号标识 (脱敏后); 缺失为空串, 显示时标未知账号。
  final String accountRef;
  final String provider;

  /// 数据来源 (脱敏后); 缺失为空串, 显示未知。
  final String source;
  final QuotaDisplayStatus status;

  /// 0..1; 仅 fresh/exhausted 且校验通过时非空, 否则 null (未知)。
  final double? ratio;
  final double? remaining;
  final double? limit;

  /// 单位原文 (脱敏后); 缺失为空串, 显示未知。
  final String unit;
  final DateTime? resetAt;
  final double? ageHours;

  bool get showsNumbers =>
      status == QuotaDisplayStatus.fresh ||
      status == QuotaDisplayStatus.exhausted;

  String get statusLabel {
    switch (status) {
      case QuotaDisplayStatus.fresh:
        return tr('新鲜');
      case QuotaDisplayStatus.exhausted:
        return tr('已用完');
      case QuotaDisplayStatus.stale:
        return tr('已过期');
      case QuotaDisplayStatus.degraded:
        return tr('数据降级');
      case QuotaDisplayStatus.unknown:
        return tr('未知');
    }
  }

  /// 百分比文案; 无可信 ratio 时未知。
  String get percentText =>
      ratio == null ? tr('未知') : '${(ratio! * 100).round()}%';

  /// 剩余/上限 + 单位; 任一缺失该项未知, 不用 ratio 反推绝对数。
  String get amountText {
    if (!showsNumbers) return tr('未知');
    final String unitText = unit.isEmpty ? tr('未知单位') : unit;
    return '${_numText(remaining)}/${_numText(limit)} $unitText';
  }

  String get sourceText => source.isEmpty ? tr('未知') : source;

  String get accountText => accountRef.isEmpty ? tr('未知账号') : accountRef;

  /// 重置倒计时; 缺失/不可解析未知, 已过明示不假装未重置。
  String resetText({DateTime? now}) {
    final DateTime? at = resetAt;
    if (at == null) return tr('未知');
    final Duration left = at.difference(now ?? DateTime.now());
    if (left.isNegative) return tr('重置时间已过');
    if (left.inDays >= 1) {
      return trf('{0}天{1}小时后重置', <Object?>[left.inDays, left.inHours % 24]);
    }
    if (left.inHours >= 1) {
      return trf('{0}小时{1}分后重置', <Object?>[left.inHours, left.inMinutes % 60]);
    }
    return trf('{0}分后重置', <Object?>[left.inMinutes]);
  }

  /// stale 数据年龄; 无 age_hours 时未知。
  String get ageText {
    final double? age = ageHours;
    if (age == null || age.isNaN || age.isInfinite || age < 0) {
      return tr('未知');
    }
    if (age < 1) return trf('数据 {0} 分钟前', <Object?>[(age * 60).round()]);
    return trf('数据 {0} 小时前', <Object?>[age.round()]);
  }

  /// 紧凑一行全文 (状态卡/无障碍/测试共用同一口径)。
  String compactLine({DateTime? now}) {
    final List<String> parts = <String>[
      accountText,
      percentText,
      amountText,
      resetText(now: now),
      statusLabel,
      trf('来源 {0}', <Object?>[sourceText]),
    ];
    if (status == QuotaDisplayStatus.stale) parts.add(ageText);
    return parts.join(' · ');
  }

  static String _numText(double? value) {
    if (value == null) return tr('未知');
    if (value == value.roundToDouble() && value.abs() <= 1e15) {
      return value.toInt().toString();
    }
    return value.toStringAsFixed(2);
  }
}

/// 强形凭据清单, 逐项对齐 #303 quota_sync._SECRET_VALUE_PATTERNS
/// + _AWS_PREFIXES (B3, head b97eb5b): 无 scheme userinfo 两形、
/// AWS 12 前缀含分组/拆分形。B2.3 合法基线不回退: 无 {40,}
/// 兜底长串, 合法 40/45 位引用、UUID、描述性 ASIA-PACIFIC 照显。
/// Bearer 不再单设长度门槛 (B4.5): 并入绑定层值形判定, 与 #303
/// 同口径 (描述性 "Bearer <redacted>" 照显, 令牌形尾巴降级)。
/// fw_ 为本层保留强形 (Fireworks key 形, #303 清单外, 只严不松)。
String _awsPrefixPattern(String prefix) => prefix.split('').join(r'[-_.\s]?');

final RegExp _secretShaped = RegExp(
  r'(-----begin [a-z ]*private key-----|'
  r'\b(?:sk|rk|pk)[-_](?:live|test|proj)?[-_]?[A-Za-z0-9]{8,}|'
  r'\bsk-(?:ant|proj)-[A-Za-z0-9_\-]{8,}|'
  r'\bgh[pousr]_[A-Za-z0-9]+|\bgithub_pat_[A-Za-z0-9_]+|'
  r'\bxox[baprs]-[A-Za-z0-9\-]{10,}|'
  '(?:^|[^A-Za-z0-9])(?:'
  '${<String>[
    'ABIA',
    'ACCA',
    'AGPA',
    'AIDA',
    'AIPA',
    'AKIA',
    'ANPA',
    'ANVA',
    'APKA',
    'AROA',
    'ASCA',
    'ASIA'
  ].map(_awsPrefixPattern).join('|')}'
  r')[-_.\s]?(?:[0-9A-Z]{16}'
  r'|(?:[0-9A-Z]{4}[-_.\s]){3}[0-9A-Z]{4}'
  r'|[0-9A-Z]{8}[-_.\s][0-9A-Z]{8})(?![A-Za-z0-9])|'
  r'\bAIza[0-9A-Za-z_\-]{20,}|'
  r'\bgl(?:pat|rt|so|cbt)[-_][A-Za-z0-9_\-]{8,}|'
  r'\bnpm[-_][A-Za-z0-9]{8,}|\bpypi[-_][A-Za-z0-9_\-]{8,}|'
  r'\bdo(?:p[-_]v1|o[-_]v1)[-_][A-Za-z0-9]{8,}|\bdopt_[A-Za-z0-9]{8,}|'
  r'\bhf[-_][A-Za-z0-9]{8,}|\bwhsec[-_][A-Za-z0-9]{8,}|'
  r'\bya29\.[A-Za-z0-9_\-]{8,}|\bSG\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}|'
  r'AWS4-HMAC|://[^/@\s]*:[^/@\s]+@|'
  // B3.1 无 scheme userinfo 两形 (冒号/等号), 对齐 #303。
  r'(?:^|[^A-Za-z0-9_.\-])[^/@\s:=]{1,64}[:=][^/@\s]{1,128}@[A-Za-z0-9.\-]+|'
  r'\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}|'
  r'\bfw_[A-Za-z0-9_\-]{8,})',
  caseSensitive: false,
);

/// B4.3 单管线规范化 (筛查专用, 显示原文不改写), 镜像 #303
/// _normalize/_screen_variants (head b97eb5b):
/// 折叠 = 区间算术 (全角/数学字母块偏移/数学希腊/圈字/罗马数字/
/// 上下标数字) + 生成表 (_latinFold/_modifierFold 由 Unicode
/// NFKD 分解生成, _confusableFold 镜像 #303 同形表含 Cherokee,
/// 1D33 修正为 G, 补 1D0B=K、β=b、γ=r);
/// 剥离 = Cf/Mn/Me 类别区间表 (_stripRanges, 二分查找);
/// 解码固定点 (见 _decodeFixedPoint) 后重折叠; 变体 = 每种子
/// plain/leet/强 leet 三形。禁逐变体打补丁: 新兄弟形由区间/
/// 类别/生成表整族覆盖。
bool _isStrippedRune(int r) {
  int lo = 0;
  int hi = _stripRanges.length ~/ 2 - 1;
  while (lo <= hi) {
    final int mid = (lo + hi) ~/ 2;
    if (r < _stripRanges[mid * 2]) {
      hi = mid - 1;
    } else if (r > _stripRanges[mid * 2 + 1]) {
      lo = mid + 1;
    } else {
      return true;
    }
  }
  return false;
}

const List<int> _mathLetterBlocks = <int>[
  0x1D400,
  0x1D434,
  0x1D468,
  0x1D49C,
  0x1D4D0,
  0x1D504,
  0x1D538,
  0x1D56C,
  0x1D5A0,
  0x1D5D4,
  0x1D608,
  0x1D63C,
];
const List<String> _romanFold = <String>[
  'I',
  'II',
  'III',
  'IV',
  'V',
  'VI',
  'VII',
  'VIII',
  'IX',
  'X',
  'XI',
  'XII',
  'L',
  'C',
  'D',
  'M',
  'i',
  'ii',
  'iii',
  'iv',
  'v',
  'vi',
  'vii',
  'viii',
  'ix',
  'x',
  'xi',
  'xii',
  'l',
  'c',
  'd',
  'm',
];
const String _greekCapitals = 'ΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡϴΣΤΥΦΧΨΩ';
const String _greekSmalls = 'αβγδεζηθικλμνξοπρςστυφχψω';

String? _foldRune(int r) {
  if (r >= 0xFF01 && r <= 0xFF5E) return String.fromCharCode(r - 0xFEE0);
  if (r == 0x3000 || r == 0x00A0 || (r >= 0x2000 && r <= 0x200A)) {
    return ' ';
  }
  // 数学字母 12 块 x 52 (块偏移算术; 保留字例外在 _modifierFold)。
  for (final int base in _mathLetterBlocks) {
    if (r >= base && r < base + 52) {
      final int off = r - base;
      return String.fromCharCode(off < 26 ? 0x41 + off : 0x61 + off - 26);
    }
  }
  // 数学希腊 5 块 x 58: 先折回希腊字母, 再走同形表 (β=b, γ=r)。
  if (r >= 0x1D6A8 && r <= 0x1D7CB) {
    final int off = (r - 0x1D6A8) % 58;
    if (off < 25) {
      final int g = _greekCapitals.runes.elementAt(off);
      return _confusableFold[g] ?? String.fromCharCode(g);
    }
    if (off >= 26 && off < 51) {
      final int g = _greekSmalls.runes.elementAt(off - 26);
      return _confusableFold[g] ?? String.fromCharCode(g);
    }
    return null;
  }
  // 数学数字 5 块 x 10。
  if (r >= 0x1D7CE && r <= 0x1D7FF) {
    return String.fromCharCode(0x30 + (r - 0x1D7CE) % 10);
  }
  // 圈字/括号字区 2460-24EA (区间算术)。
  if (r >= 0x2460 && r <= 0x2473) return '${r - 0x2460 + 1}';
  if (r >= 0x2474 && r <= 0x2487) return '${r - 0x2474 + 1}';
  if (r >= 0x2488 && r <= 0x249B) return '${r - 0x2488 + 1}.';
  if (r >= 0x249C && r <= 0x24B5) {
    return String.fromCharCode(0x61 + r - 0x249C);
  }
  if (r >= 0x24B6 && r <= 0x24CF) {
    return String.fromCharCode(0x41 + r - 0x24B6);
  }
  if (r >= 0x24D0 && r <= 0x24E9) {
    return String.fromCharCode(0x61 + r - 0x24D0);
  }
  if (r == 0x24EA) return '0';
  // 罗马数字 2160-217F。
  if (r >= 0x2160 && r <= 0x217F) return _romanFold[r - 0x2160];
  // 上标/下标数字。
  if (r >= 0x2070 && r <= 0x2079) {
    return String.fromCharCode(0x30 + r - 0x2070);
  }
  if (r >= 0x2080 && r <= 0x2089) {
    return String.fromCharCode(0x30 + r - 0x2080);
  }
  return _latinFold[r] ?? _modifierFold[r] ?? _confusableFold[r];
}

String _foldForScreen(String text) {
  final StringBuffer out = StringBuffer();
  for (final int r in text.runes) {
    if (_isStrippedRune(r)) continue;
    out.write(_foldRune(r) ?? String.fromCharCode(r));
  }
  return out.toString();
}

/// 实体边界多解析 (镜像 #303 _entity_boundary_parse 三策略):
/// &#x70assword 的短 hex 形、&#X104; 的 x-十进制形、&#1123 的
/// 有界十进制形, 每策略一颗种子全筛, 不靠单一正则。
String _entityBoundaryParse(String text, String strategy) {
  String? chr(int v) => (v >= 32 && v < 127) ? String.fromCharCode(v) : null;
  if (strategy == 'short-hex') {
    return text.replaceAllMapped(
      RegExp(r'&#[xX]0*([0-9a-fA-F]{2});?(?=[0-9a-zA-Z&;])'),
      (Match m) => chr(int.parse(m.group(1)!, radix: 16)) ?? m.group(0)!,
    );
  }
  if (strategy == 'x-decimal') {
    return text.replaceAllMapped(
      RegExp(r'&#[xX]0*(\d{2,3});?'),
      (Match m) => chr(int.parse(m.group(1)!)) ?? m.group(0)!,
    );
  }
  return text.replaceAllMapped(
    RegExp(r'&#0*(\d{2,3})(?=\d)'),
    (Match m) => chr(int.parse(m.group(1)!)) ?? m.group(0)!,
  );
}

String _decodeOnce(String text, String? strategy) {
  String s = text;
  if (s.contains('%')) {
    s = s.replaceAllMapped(
      RegExp(r'%[uU]([0-9a-fA-F]{4})'),
      (Match m) => String.fromCharCode(int.parse(m.group(1)!, radix: 16)),
    );
    // 深百分号链一趟折叠 (%252525...61 -> a), 层数不作边界。
    s = s.replaceAllMapped(
      RegExp(r'%(?:25)+([0-9a-fA-F]{2})'),
      (Match m) => String.fromCharCode(int.parse(m.group(1)!, radix: 16)),
    );
    // 百分号按 UTF-8 解码 (对齐 unquote): 连续 %XX 先拼字节再解,
    // 全角/西里尔等非 ASCII 形 (%EF%BD%93, %D1%95) 还原后折叠。
    s = s.replaceAllMapped(RegExp(r'(?:%[0-9a-fA-F]{2})+'), (Match m) {
      final String hex = m.group(0)!.replaceAll('%', '');
      final List<int> bytes = <int>[
        for (int i = 0; i < hex.length; i += 2)
          int.parse(hex.substring(i, i + 2), radix: 16),
      ];
      return utf8.decode(bytes, allowMalformed: true);
    });
  }
  if (s.contains(r'\u') || s.contains(r'\U') || s.contains(r'\x')) {
    s = s.replaceAllMapped(
      RegExp(r'\\+(?=[uU](?:[0-9a-fA-F]{4}|\{[0-9a-fA-F]+\})'
          r'|x[0-9a-fA-F]{2})'),
      (Match m) => r'\',
    );
    s = s.replaceAllMapped(RegExp(r'\\[uU]\{([0-9a-fA-F]+)\}'), (Match m) {
      final int v = int.parse(m.group(1)!, radix: 16);
      return v <= 0x10FFFF ? String.fromCharCode(v) : m.group(0)!;
    });
    s = s.replaceAllMapped(RegExp(r'\\U([0-9a-fA-F]{8})'), (Match m) {
      final int v = int.parse(m.group(1)!, radix: 16);
      return v <= 0x10FFFF ? String.fromCharCode(v) : m.group(0)!;
    });
    s = s.replaceAllMapped(
      RegExp(r'\\u([0-9a-fA-F]{4})'),
      (Match m) => String.fromCharCode(int.parse(m.group(1)!, radix: 16)),
    );
    s = s.replaceAllMapped(
      RegExp(r'\\x([0-9a-fA-F]{2})'),
      (Match m) => String.fromCharCode(int.parse(m.group(1)!, radix: 16)),
    );
  }
  if (strategy != null && s.contains('&')) {
    s = _entityBoundaryParse(s, strategy);
  }
  if (s.contains('&')) {
    // 规范实体解码: 数值 (hex/十进制, 分号可缺) + 命名实体表
    // (数学/符号族整族, &sopf;&kopf; 形) + &amp; 双编码下一轮。
    s = s.replaceAllMapped(RegExp(r'&#[xX]([0-9a-fA-F]+);?'), (Match m) {
      final int v = int.parse(m.group(1)!, radix: 16);
      return v <= 0x10FFFF ? String.fromCharCode(v) : m.group(0)!;
    });
    s = s.replaceAllMapped(RegExp(r'&#(\d+);?'), (Match m) {
      final int v = int.parse(m.group(1)!);
      return v <= 0x10FFFF ? String.fromCharCode(v) : m.group(0)!;
    });
    s = s.replaceAllMapped(RegExp(r'&([A-Za-z][A-Za-z0-9]{1,31});'), (Match m) {
      final int? v = _namedEntities[m.group(1)];
      return v == null ? m.group(0)! : String.fromCharCode(v);
    });
    s = s.replaceAll('&amp;', '&');
    s = s.replaceAllMapped(RegExp(r'&amp(?![A-Za-z0-9=])'), (Match m) => '&');
  }
  return _foldForScreen(s);
}

/// 解码到固定点, 不设轮数硬顶 (镜像 #303): 每步解码严格缩短
/// 编码 (%XX 3->1, \uXXXX 6->1, &#NNN; >=5->1), seen 集防环,
/// 合法文本 1-2 轮稳定。256 轮仅作病态输入安全闸 (深百分号链
/// 已一趟折叠, 正常链远不及此)。
String _decodeFixedPoint(String seed, String? strategy) {
  String text = seed;
  final Set<String> seen = <String>{text};
  for (int i = 0; i < 256; i++) {
    final String next = _decodeOnce(text, strategy);
    if (next == text || !seen.add(next)) return next;
    text = next;
  }
  return text;
}

String _foldProtectingIdentifiers(String text, String Function(String) fold) {
  final String protected = text
      .replaceAllMapped(
          RegExp(r'auth0', caseSensitive: false), (Match m) => '\uE000')
      .replaceAllMapped(
          RegExp(r'oauth2', caseSensitive: false), (Match m) => '\uE001');
  return fold(protected)
      .replaceAll('\uE000', 'auth0')
      .replaceAll('\uE001', 'oauth2');
}

const Map<String, String> _leetDigits = <String, String>{
  '0': 'o',
  '1': 'i',
  '3': 'e',
  '4': 'a',
  '5': 's',
  '7': 't',
  '8': 'b',
};

String _leetFold(String text) {
  String fold(String t) => t
      .replaceAllMapped(
        RegExp(r'(?<=[A-Za-z])[0134578](?=[A-Za-z])'),
        (Match m) => _leetDigits[m.group(0)]!,
      )
      .replaceAll('@', 'a')
      .replaceAll(r'$', 's');
  return _foldProtectingIdentifiers(text, fold);
}

String _leetFoldAggressive(String text) {
  String fold(String t) => t.replaceAllMapped(
        RegExp(r'[@$0134578!]'),
        (Match m) => const <String, String>{
          '@': 'a',
          r'$': 's',
          '0': 'o',
          '1': 'i',
          '3': 'e',
          '4': 'a',
          '5': 's',
          '7': 't',
          '8': 'b',
          '!': 'i',
        }[m.group(0)]!,
      );
  return _foldProtectingIdentifiers(text, fold);
}

/// 筛查变体: plain/leet/强 leet x 每颗解码种子 (规范 + 实体
/// 三策略, 去重)。实体可能解码中途才出现 (%26%23x70...),
/// 三策略无条件作种子 (镜像 #303 B4-R46)。
List<(String, bool)> _screenVariants(String value) {
  final List<String> seeds = <String>[_foldForScreen(value)];
  for (final String? strategy in <String?>[
    null,
    'short-hex',
    'x-decimal',
    'bounded-decimal',
  ]) {
    final String text = _decodeFixedPoint(seeds[0], strategy);
    if (!seeds.contains(text)) seeds.add(text);
  }
  // 变体去重 (plain 标记取或): 无 leet 字符的正常文本三形相同,
  // 只筛一次; 强形仍只查 plain/解码种子。
  final Map<String, bool> byVariant = <String, bool>{};
  for (final String seed in seeds) {
    byVariant[seed] = true;
    byVariant.putIfAbsent(_leetFold(seed), () => false);
    byVariant.putIfAbsent(_leetFoldAggressive(seed), () => false);
  }
  return byVariant.entries
      .map((MapEntry<String, bool> e) => (e.key, e.value))
      .toList();
}

/// B4.4 绑定层 (镜像 #303 plan A): 凭据主体 + 绑定语法 (赋值/
/// 系词/冒号/邻接/分段) + 值形判定; 描述歧义放行 (password
/// policy / the password is banana / secret window / tokenizer)。
const List<String> _strongSubjects = <String>[
  'password',
  'passwd',
  'passphrase',
  'passcode',
  'passkey',
  'pwd',
  'pswd',
  'apikey',
  'accesstoken',
  'refreshtoken',
  'authtoken',
  'clientsecret',
  'privatekey',
  'secretkey',
  'accesskey',
  'masterkey',
  'signingkey',
  'encryptionkey',
  'sessionkey',
  'authkey',
  'secret',
  'token',
  'credential',
  'credentials',
  'cookie',
  'bearer',
];
const List<String> _weakSubjects = <String>[
  'auth',
  'oauth',
  'session',
  'cred',
  'creds',
  'pass',
  'key',
  'keys',
  'pin',
  'otp',
  'pw',
];
final String _subjectAlt = (<String>[..._strongSubjects, ..._weakSubjects]
      ..sort((String a, String b) => b.length.compareTo(a.length)))
    .join('|');
const Set<String> _filler = <String>{'value', 'code', 'string', 'text'};
const List<String> _benignCompounds = <String>[
  'tokenizer',
  'secretary',
  'secretariat',
  'auth0',
  'oauth2',
];
const Map<String, String> _compoundSubjects = <String, String>{
  'pass word': 'password',
  'pass phrase': 'passphrase',
  'pass code': 'passcode',
  'pass key': 'passkey',
  'api key': 'apikey',
  'private key': 'privatekey',
  'secret key': 'secretkey',
  'access key': 'accesskey',
  'master key': 'masterkey',
  'signing key': 'signingkey',
  'encryption key': 'encryptionkey',
  'session key': 'sessionkey',
  'auth key': 'authkey',
  'access token': 'accesstoken',
  'refresh token': 'refreshtoken',
  'auth token': 'authtoken',
  'id token': 'authtoken',
  'client secret': 'clientsecret',
  'session cookie': 'cookie',
  'bearer token': 'bearer',
  'bearer tokens': 'bearer',
};

double _vowelRatio(String text) {
  final List<int> letters = text
      .toLowerCase()
      .runes
      .where((int r) => r >= 0x61 && r <= 0x7A)
      .toList();
  if (letters.isEmpty) return 0;
  final int vowels =
      letters.where((int r) => 'aeiou'.contains(String.fromCharCode(r))).length;
  return vowels / letters.length;
}

bool _sequentialAlpha(String seg) {
  final String low = seg.toLowerCase();
  if (low.length < 6 || !RegExp(r'^[a-z]+$').hasMatch(low)) {
    return false;
  }
  final Set<int> diffs = <int>{
    for (int i = 0; i + 1 < low.length; i++)
      low.codeUnitAt(i + 1) - low.codeUnitAt(i),
  };
  return diffs.length == 1 && (diffs.single == 1 || diffs.single == -1);
}

bool _boundValue(String tok0) {
  final String tok = tok0.replaceAll(
      RegExp(r'''^[.,;:!?"'()\[\]{}<>]+|[.,;:!?"'()\[\]{}<>]+$'''), '');
  if (tok.length < 2) return false;
  final bool hasDigit = RegExp(r'\d').hasMatch(tok);
  final bool hasAlpha = RegExp(r'[A-Za-z]').hasMatch(tok);
  if (!hasAlpha && hasDigit) return tok.length >= 2;
  if (hasDigit && hasAlpha) return tok.length >= 4;
  if (_sequentialAlpha(tok)) return true;
  return tok.length >= 8 &&
      RegExp(r'^[A-Za-z]+$').hasMatch(tok) &&
      _vowelRatio(tok) <= 0.15;
}

bool _segmentValue(String seg, {bool weak = false}) {
  final bool hasDigit = RegExp(r'\d').hasMatch(seg);
  final bool hasAlpha = RegExp(r'[A-Za-z]').hasMatch(seg);
  if (!hasAlpha && hasDigit) return seg.length >= (weak ? 6 : 4);
  if (_sequentialAlpha(seg)) return !weak;
  final int digits = RegExp(r'\d').allMatches(seg).length;
  if (digits > 0 && hasAlpha) {
    if (weak) return seg.length >= 8 && digits / seg.length > 0.3;
    return seg.length >= 6 && digits / seg.length > 0.3;
  }
  if (RegExp(r'^[0-9a-fA-F]{8,}$').hasMatch(seg) && digits > 0) {
    return true;
  }
  return seg.length >= 10 &&
      RegExp(r'^[A-Za-z]+$').hasMatch(seg) &&
      _vowelRatio(seg) <= 0.15;
}

bool _placeholder(String value0) {
  final String value =
      value0.replaceAll(RegExp(r'''^[.,;:!?"']+|[.,;:!?"']+$'''), '');
  return RegExp(r'^[<\[{].*[>\]}]$').hasMatch(value) ||
      RegExp(r'^[*xX•·._-]+$').hasMatch(value);
}

List<String> _segments(String text) {
  final String spaced = text
      .replaceAllMapped(RegExp(r'(?<=[a-z0-9])(?=[A-Z])'), (Match m) => ' ')
      .replaceAllMapped(RegExp(r'(?<=[A-Z])(?=[A-Z][a-z])'), (Match m) => ' ');
  return spaced
      .split(RegExp(r'[^A-Za-z0-9]+'))
      .where((String s) => s.isNotEmpty)
      .map((String s) => s.toLowerCase())
      .toList();
}

List<String> _mergeCompoundSegments(List<String> segments) {
  final List<String> merged = <String>[];
  int i = 0;
  while (i < segments.length) {
    if (i + 1 < segments.length) {
      final String? hit =
          _compoundSubjects['${segments[i]} ${segments[i + 1]}'];
      if (hit != null) {
        merged.add(hit);
        i += 2;
        continue;
      }
    }
    merged.add(segments[i]);
    i += 1;
  }
  return merged;
}

bool _segmentBindingHit(String variant) {
  final List<String> segments = _mergeCompoundSegments(_segments(variant));
  for (int i = 0; i < segments.length; i++) {
    final String seg = segments[i];
    if (_benignCompounds.any(seg.startsWith)) continue;
    final bool strong = _strongSubjects.contains(seg);
    final bool weak = _weakSubjects.contains(seg);
    if (strong || weak) {
      String? next = i + 1 < segments.length ? segments[i + 1] : null;
      if (next != null && _filler.contains(next) && i + 2 < segments.length) {
        next = segments[i + 2];
      }
      if (next != null) {
        if ((seg == 'pin' || seg == 'otp') &&
            RegExp(r'^\d+$').hasMatch(next) &&
            next.length >= 4) {
          return true;
        }
        if (_segmentValue(next, weak: weak)) return true;
      }
      continue;
    }
    for (final String subject in _strongSubjects) {
      final int idx = seg.indexOf(subject);
      if (idx < 0) continue;
      final String rest = seg.substring(idx + subject.length);
      if (RegExp(r'^\d+$').hasMatch(rest) &&
          rest.length >= (idx == 0 ? 2 : 4)) {
        return true;
      }
      if (idx == 0 && rest.isNotEmpty && _segmentValue(rest)) {
        return true;
      }
    }
    for (final String subject in <String>['pin', 'otp']) {
      if (seg.startsWith(subject) &&
          RegExp(r'^\d+$').hasMatch(seg.substring(subject.length)) &&
          seg.length - subject.length >= 4) {
        return true;
      }
    }
  }
  return false;
}

String _joinCompoundSubjects(String text) {
  String s = text;
  s = s.replaceAllMapped(
    RegExp(r'\bpass[^A-Za-z0-9]+(word|phrase|code|key)\b',
        caseSensitive: false),
    (Match m) => 'pass${m.group(1)!.toLowerCase()}',
  );
  s = s.replaceAllMapped(
    RegExp(
        r'\b(api|private|access|secret|auth|master|signing|encryption|session)[^A-Za-z0-9]+key\b',
        caseSensitive: false),
    (Match m) => '${m.group(1)!.toLowerCase()}key',
  );
  s = s.replaceAllMapped(
    RegExp(r'\b(access|refresh|auth|id)[^A-Za-z0-9]+token\b',
        caseSensitive: false),
    (Match m) => '${m.group(1)!.toLowerCase()}token',
  );
  s = s.replaceAllMapped(
    RegExp(r'\bclient[^A-Za-z0-9]+secret\b', caseSensitive: false),
    (Match m) => 'clientsecret',
  );
  s = s.replaceAllMapped(
    RegExp(r'\bsession[^A-Za-z0-9]+cookie\b', caseSensitive: false),
    (Match m) => 'cookie',
  );
  s = s.replaceAllMapped(
    RegExp(r'\bbearer[^A-Za-z0-9]+tokens?\b', caseSensitive: false),
    (Match m) => 'bearer',
  );
  return s;
}

final RegExp _assignBinding = RegExp(
  '(?<![A-Za-z0-9])($_subjectAlt)'
  r'''["']?\s*(?:=|=>)\s*["']?(\S{2,128})''',
  caseSensitive: false,
);
final RegExp _jsonBinding = RegExp(
  '(?<![A-Za-z0-9])($_subjectAlt)'
  r'''["']\s*:\s*["']([^"']{2,128})["']''',
  caseSensitive: false,
);
final RegExp _copulaBinding = RegExp(
  '(?<![A-Za-z0-9])($_subjectAlt)'
  r'''(\s*:\s*|\s+(?:is|equals|was)\s+|\s*[-—|]\s+|\s+)'''
  r'''(?:(value|code|string|text)(?:\s+(?:is|equals)\s+|\s*[:=]\s*|\s+))?'''
  r'''["']?([A-Za-z0-9][A-Za-z0-9._~+/=-]{1,127})''',
  caseSensitive: false,
);

bool _proseBindingHit(String variant) {
  final String text = _joinCompoundSubjects(variant);
  for (final Match m in _assignBinding.allMatches(text)) {
    if (!_placeholder(m.group(2)!)) return true;
  }
  for (final Match m in _jsonBinding.allMatches(text)) {
    if (!_placeholder(m.group(2)!)) return true;
  }
  for (final Match m in _copulaBinding.allMatches(text)) {
    final String subject = m.group(1)!.toLowerCase();
    final String value = m.group(4)!;
    if (_placeholder(value)) continue;
    if (_strongSubjects.contains(subject)) {
      final bool explicit = m.group(3) != null ||
          RegExp(r'[:\-—|]|\b(?:is|equals|was)\b', caseSensitive: false)
              .hasMatch(m.group(2)!);
      final int digits = RegExp(r'\d').allMatches(value).length;
      if (_boundValue(value) &&
          (explicit ||
              digits != 1 ||
              value.length <= 8 ||
              _vowelRatio(value) < 0.3)) {
        return true;
      }
    } else if (subject == 'pin' || subject == 'otp') {
      if (RegExp(r'^\d+$').hasMatch(value) && value.length >= 4) {
        return true;
      }
    }
  }
  return false;
}

String? _b64DecodedText(String candidate) {
  if (candidate.length < 16 || candidate.length > 8192) return null;
  final String body = candidate.replaceAll(RegExp(r'=+$'), '');
  if (body.length % 4 == 1) return null;
  final String std = body.replaceAll('-', '+').replaceAll('_', '/');
  final String padded = std + '=' * ((4 - std.length % 4) % 4);
  List<int> raw;
  try {
    raw = base64Decode(padded);
  } catch (_) {
    return null;
  }
  if (raw.length < 4) return null;
  String text;
  try {
    text = utf8.decode(raw);
  } catch (_) {
    return null;
  }
  if (text.isEmpty) return null;
  final int printable = text.runes
      .where((int r) => (r >= 32 && r != 127) || r == 10 || r == 13 || r == 9)
      .length;
  if (printable / text.runes.length < 0.95) return null;
  return text;
}

bool _strongShapeHit(String variant) {
  if (_secretShaped.hasMatch(variant)) return true;
  // 空白压实复查 (镜像 #303 compact): sk -x / s k-x / ghp_ x 形。
  final String compact = variant.replaceAll(RegExp(r'\s+'), '');
  if (compact != variant && _secretShaped.hasMatch(compact)) {
    return true;
  }
  return false;
}

/// base64 解出强形/绑值才命中 (镜像 #303 _base64_binding_hit,
/// 深度有界 3); base64 描述散文 (hello world / secret window)
/// 豁免照显。
bool _base64BindingHit(String variant, int depth) {
  if (depth >= 3) return false;
  int seen = 0;
  for (final Match m in RegExp(r'[A-Za-z0-9+/=_-]{16,}').allMatches(variant)) {
    if (++seen > 64) break;
    final String? decoded = _b64DecodedText(m.group(0)!);
    if (decoded != null && _isSecretShapedText(decoded, depth + 1)) {
      return true;
    }
  }
  return false;
}

bool _isSecretShapedText(String value, int depth) {
  final String trimmed = value.trim();
  if (trimmed.isEmpty) return false;
  // UUID / ISO 时间戳标识形豁免 (镜像 #303)。
  if (RegExp(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$',
          caseSensitive: false)
      .hasMatch(trimmed)) {
    return false;
  }
  if (RegExp(r'^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}'
          r'(?::\d{2}(?:\.\d+)?)?(?:[Zz]|[+-]\d{2}:?\d{2})?$')
      .hasMatch(trimmed)) {
    return false;
  }
  for (final (String variant, bool plainSeed) in _screenVariants(value)) {
    if (_proseBindingHit(variant)) return true;
    if (_segmentBindingHit(variant)) return true;
    // 强形只查 plain/解码种子: leet 折叠会把描述词制造成熵形。
    if (plainSeed) {
      if (_strongShapeHit(variant)) return true;
      if (_base64BindingHit(variant, depth)) return true;
    }
  }
  return false;
}

/// M-b 扫描长度上限: 显示只截 64 字, 扫前 1024 字足够且防极端
/// 长文本二次扫描耗时。
bool _isSecretShaped(Object? value) {
  if (value == null) return false;
  String text = value.toString().trim();
  if (text.isEmpty) return false;
  if (text.length > 1024) text = text.substring(0, 1024);
  return _isSecretShapedText(text, 0);
}

// dart format off
const List<int> _stripRanges = <int>[
  0xAD, 0xAD, 0x300, 0x36F, 0x483, 0x489, 0x591, 0x5BD, 0x5BF, 0x5BF, 0x5C1, 0x5C2,
  0x5C4, 0x5C5, 0x5C7, 0x5C7, 0x600, 0x605, 0x610, 0x61A, 0x61C, 0x61C, 0x64B, 0x65F,
  0x670, 0x670, 0x6D6, 0x6DD, 0x6DF, 0x6E4, 0x6E7, 0x6E8, 0x6EA, 0x6ED, 0x70F, 0x70F,
  0x711, 0x711, 0x730, 0x74A, 0x7A6, 0x7B0, 0x7EB, 0x7F3, 0x7FD, 0x7FD, 0x816, 0x819,
  0x81B, 0x823, 0x825, 0x827, 0x829, 0x82D, 0x859, 0x85B, 0x890, 0x891, 0x898, 0x89F,
  0x8CA, 0x902, 0x93A, 0x93A, 0x93C, 0x93C, 0x941, 0x948, 0x94D, 0x94D, 0x951, 0x957,
  0x962, 0x963, 0x981, 0x981, 0x9BC, 0x9BC, 0x9C1, 0x9C4, 0x9CD, 0x9CD, 0x9E2, 0x9E3,
  0x9FE, 0x9FE, 0xA01, 0xA02, 0xA3C, 0xA3C, 0xA41, 0xA42, 0xA47, 0xA48, 0xA4B, 0xA4D,
  0xA51, 0xA51, 0xA70, 0xA71, 0xA75, 0xA75, 0xA81, 0xA82, 0xABC, 0xABC, 0xAC1, 0xAC5,
  0xAC7, 0xAC8, 0xACD, 0xACD, 0xAE2, 0xAE3, 0xAFA, 0xAFF, 0xB01, 0xB01, 0xB3C, 0xB3C,
  0xB3F, 0xB3F, 0xB41, 0xB44, 0xB4D, 0xB4D, 0xB55, 0xB56, 0xB62, 0xB63, 0xB82, 0xB82,
  0xBC0, 0xBC0, 0xBCD, 0xBCD, 0xC00, 0xC00, 0xC04, 0xC04, 0xC3C, 0xC3C, 0xC3E, 0xC40,
  0xC46, 0xC48, 0xC4A, 0xC4D, 0xC55, 0xC56, 0xC62, 0xC63, 0xC81, 0xC81, 0xCBC, 0xCBC,
  0xCBF, 0xCBF, 0xCC6, 0xCC6, 0xCCC, 0xCCD, 0xCE2, 0xCE3, 0xD00, 0xD01, 0xD3B, 0xD3C,
  0xD41, 0xD44, 0xD4D, 0xD4D, 0xD62, 0xD63, 0xD81, 0xD81, 0xDCA, 0xDCA, 0xDD2, 0xDD4,
  0xDD6, 0xDD6, 0xE31, 0xE31, 0xE34, 0xE3A, 0xE47, 0xE4E, 0xEB1, 0xEB1, 0xEB4, 0xEBC,
  0xEC8, 0xECE, 0xF18, 0xF19, 0xF35, 0xF35, 0xF37, 0xF37, 0xF39, 0xF39, 0xF71, 0xF7E,
  0xF80, 0xF84, 0xF86, 0xF87, 0xF8D, 0xF97, 0xF99, 0xFBC, 0xFC6, 0xFC6, 0x102D, 0x1030,
  0x1032, 0x1037, 0x1039, 0x103A, 0x103D, 0x103E, 0x1058, 0x1059, 0x105E, 0x1060, 0x1071, 0x1074,
  0x1082, 0x1082, 0x1085, 0x1086, 0x108D, 0x108D, 0x109D, 0x109D, 0x135D, 0x135F, 0x1712, 0x1714,
  0x1732, 0x1733, 0x1752, 0x1753, 0x1772, 0x1773, 0x17B4, 0x17B5, 0x17B7, 0x17BD, 0x17C6, 0x17C6,
  0x17C9, 0x17D3, 0x17DD, 0x17DD, 0x180B, 0x180F, 0x1885, 0x1886, 0x18A9, 0x18A9, 0x1920, 0x1922,
  0x1927, 0x1928, 0x1932, 0x1932, 0x1939, 0x193B, 0x1A17, 0x1A18, 0x1A1B, 0x1A1B, 0x1A56, 0x1A56,
  0x1A58, 0x1A5E, 0x1A60, 0x1A60, 0x1A62, 0x1A62, 0x1A65, 0x1A6C, 0x1A73, 0x1A7C, 0x1A7F, 0x1A7F,
  0x1AB0, 0x1ACE, 0x1B00, 0x1B03, 0x1B34, 0x1B34, 0x1B36, 0x1B3A, 0x1B3C, 0x1B3C, 0x1B42, 0x1B42,
  0x1B6B, 0x1B73, 0x1B80, 0x1B81, 0x1BA2, 0x1BA5, 0x1BA8, 0x1BA9, 0x1BAB, 0x1BAD, 0x1BE6, 0x1BE6,
  0x1BE8, 0x1BE9, 0x1BED, 0x1BED, 0x1BEF, 0x1BF1, 0x1C2C, 0x1C33, 0x1C36, 0x1C37, 0x1CD0, 0x1CD2,
  0x1CD4, 0x1CE0, 0x1CE2, 0x1CE8, 0x1CED, 0x1CED, 0x1CF4, 0x1CF4, 0x1CF8, 0x1CF9, 0x1DC0, 0x1DFF,
  0x200B, 0x200F, 0x202A, 0x202E, 0x2060, 0x2064, 0x2066, 0x206F, 0x20D0, 0x20F0, 0x2CEF, 0x2CF1,
  0x2D7F, 0x2D7F, 0x2DE0, 0x2DFF, 0x302A, 0x302D, 0x3099, 0x309A, 0xA66F, 0xA672, 0xA674, 0xA67D,
  0xA69E, 0xA69F, 0xA6F0, 0xA6F1, 0xA802, 0xA802, 0xA806, 0xA806, 0xA80B, 0xA80B, 0xA825, 0xA826,
  0xA82C, 0xA82C, 0xA8C4, 0xA8C5, 0xA8E0, 0xA8F1, 0xA8FF, 0xA8FF, 0xA926, 0xA92D, 0xA947, 0xA951,
  0xA980, 0xA982, 0xA9B3, 0xA9B3, 0xA9B6, 0xA9B9, 0xA9BC, 0xA9BD, 0xA9E5, 0xA9E5, 0xAA29, 0xAA2E,
  0xAA31, 0xAA32, 0xAA35, 0xAA36, 0xAA43, 0xAA43, 0xAA4C, 0xAA4C, 0xAA7C, 0xAA7C, 0xAAB0, 0xAAB0,
  0xAAB2, 0xAAB4, 0xAAB7, 0xAAB8, 0xAABE, 0xAABF, 0xAAC1, 0xAAC1, 0xAAEC, 0xAAED, 0xAAF6, 0xAAF6,
  0xABE5, 0xABE5, 0xABE8, 0xABE8, 0xABED, 0xABED, 0xFB1E, 0xFB1E, 0xFE00, 0xFE0F, 0xFE20, 0xFE2F,
  0xFEFF, 0xFEFF, 0xFFF9, 0xFFFB, 0x101FD, 0x101FD, 0x102E0, 0x102E0, 0x10376, 0x1037A, 0x10A01, 0x10A03,
  0x10A05, 0x10A06, 0x10A0C, 0x10A0F, 0x10A38, 0x10A3A, 0x10A3F, 0x10A3F, 0x10AE5, 0x10AE6, 0x10D24, 0x10D27,
  0x10EAB, 0x10EAC, 0x10EFD, 0x10EFF, 0x10F46, 0x10F50, 0x10F82, 0x10F85, 0x11001, 0x11001, 0x11038, 0x11046,
  0x11070, 0x11070, 0x11073, 0x11074, 0x1107F, 0x11081, 0x110B3, 0x110B6, 0x110B9, 0x110BA, 0x110BD, 0x110BD,
  0x110C2, 0x110C2, 0x110CD, 0x110CD, 0x11100, 0x11102, 0x11127, 0x1112B, 0x1112D, 0x11134, 0x11173, 0x11173,
  0x11180, 0x11181, 0x111B6, 0x111BE, 0x111C9, 0x111CC, 0x111CF, 0x111CF, 0x1122F, 0x11231, 0x11234, 0x11234,
  0x11236, 0x11237, 0x1123E, 0x1123E, 0x11241, 0x11241, 0x112DF, 0x112DF, 0x112E3, 0x112EA, 0x11300, 0x11301,
  0x1133B, 0x1133C, 0x11340, 0x11340, 0x11366, 0x1136C, 0x11370, 0x11374, 0x11438, 0x1143F, 0x11442, 0x11444,
  0x11446, 0x11446, 0x1145E, 0x1145E, 0x114B3, 0x114B8, 0x114BA, 0x114BA, 0x114BF, 0x114C0, 0x114C2, 0x114C3,
  0x115B2, 0x115B5, 0x115BC, 0x115BD, 0x115BF, 0x115C0, 0x115DC, 0x115DD, 0x11633, 0x1163A, 0x1163D, 0x1163D,
  0x1163F, 0x11640, 0x116AB, 0x116AB, 0x116AD, 0x116AD, 0x116B0, 0x116B5, 0x116B7, 0x116B7, 0x1171D, 0x1171F,
  0x11722, 0x11725, 0x11727, 0x1172B, 0x1182F, 0x11837, 0x11839, 0x1183A, 0x1193B, 0x1193C, 0x1193E, 0x1193E,
  0x11943, 0x11943, 0x119D4, 0x119D7, 0x119DA, 0x119DB, 0x119E0, 0x119E0, 0x11A01, 0x11A0A, 0x11A33, 0x11A38,
  0x11A3B, 0x11A3E, 0x11A47, 0x11A47, 0x11A51, 0x11A56, 0x11A59, 0x11A5B, 0x11A8A, 0x11A96, 0x11A98, 0x11A99,
  0x11C30, 0x11C36, 0x11C38, 0x11C3D, 0x11C3F, 0x11C3F, 0x11C92, 0x11CA7, 0x11CAA, 0x11CB0, 0x11CB2, 0x11CB3,
  0x11CB5, 0x11CB6, 0x11D31, 0x11D36, 0x11D3A, 0x11D3A, 0x11D3C, 0x11D3D, 0x11D3F, 0x11D45, 0x11D47, 0x11D47,
  0x11D90, 0x11D91, 0x11D95, 0x11D95, 0x11D97, 0x11D97, 0x11EF3, 0x11EF4, 0x11F00, 0x11F01, 0x11F36, 0x11F3A,
  0x11F40, 0x11F40, 0x11F42, 0x11F42, 0x13430, 0x13440, 0x13447, 0x13455, 0x16AF0, 0x16AF4, 0x16B30, 0x16B36,
  0x16F4F, 0x16F4F, 0x16F8F, 0x16F92, 0x16FE4, 0x16FE4, 0x1BC9D, 0x1BC9E, 0x1BCA0, 0x1BCA3, 0x1CF00, 0x1CF2D,
  0x1CF30, 0x1CF46, 0x1D167, 0x1D169, 0x1D173, 0x1D182, 0x1D185, 0x1D18B, 0x1D1AA, 0x1D1AD, 0x1D242, 0x1D244,
  0x1DA00, 0x1DA36, 0x1DA3B, 0x1DA6C, 0x1DA75, 0x1DA75, 0x1DA84, 0x1DA84, 0x1DA9B, 0x1DA9F, 0x1DAA1, 0x1DAAF,
  0x1E000, 0x1E006, 0x1E008, 0x1E018, 0x1E01B, 0x1E021, 0x1E023, 0x1E024, 0x1E026, 0x1E02A, 0x1E08F, 0x1E08F,
  0x1E130, 0x1E136, 0x1E2AE, 0x1E2AE, 0x1E2EC, 0x1E2EF, 0x1E4EC, 0x1E4EF, 0x1E8D0, 0x1E8D6, 0x1E944, 0x1E94A,
  0xE0001, 0xE0001, 0xE0020, 0xE007F, 0xE0100, 0xE01EF,
];

const Map<int, String> _latinFold = <int, String>{
  0xC0: 'A', 0xC1: 'A', 0xC2: 'A', 0xC3: 'A', 0xC4: 'A', 0xC5: 'A',
  0xC7: 'C', 0xC8: 'E', 0xC9: 'E', 0xCA: 'E', 0xCB: 'E', 0xCC: 'I',
  0xCD: 'I', 0xCE: 'I', 0xCF: 'I', 0xD1: 'N', 0xD2: 'O', 0xD3: 'O',
  0xD4: 'O', 0xD5: 'O', 0xD6: 'O', 0xD9: 'U', 0xDA: 'U', 0xDB: 'U',
  0xDC: 'U', 0xDD: 'Y', 0xE0: 'a', 0xE1: 'a', 0xE2: 'a', 0xE3: 'a',
  0xE4: 'a', 0xE5: 'a', 0xE7: 'c', 0xE8: 'e', 0xE9: 'e', 0xEA: 'e',
  0xEB: 'e', 0xEC: 'i', 0xED: 'i', 0xEE: 'i', 0xEF: 'i', 0xF1: 'n',
  0xF2: 'o', 0xF3: 'o', 0xF4: 'o', 0xF5: 'o', 0xF6: 'o', 0xF9: 'u',
  0xFA: 'u', 0xFB: 'u', 0xFC: 'u', 0xFD: 'y', 0xFF: 'y', 0x100: 'A',
  0x101: 'a', 0x102: 'A', 0x103: 'a', 0x104: 'A', 0x105: 'a', 0x106: 'C',
  0x107: 'c', 0x108: 'C', 0x109: 'c', 0x10A: 'C', 0x10B: 'c', 0x10C: 'C',
  0x10D: 'c', 0x10E: 'D', 0x10F: 'd', 0x112: 'E', 0x113: 'e', 0x114: 'E',
  0x115: 'e', 0x116: 'E', 0x117: 'e', 0x118: 'E', 0x119: 'e', 0x11A: 'E',
  0x11B: 'e', 0x11C: 'G', 0x11D: 'g', 0x11E: 'G', 0x11F: 'g', 0x120: 'G',
  0x121: 'g', 0x122: 'G', 0x123: 'g', 0x124: 'H', 0x125: 'h', 0x128: 'I',
  0x129: 'i', 0x12A: 'I', 0x12B: 'i', 0x12C: 'I', 0x12D: 'i', 0x12E: 'I',
  0x12F: 'i', 0x130: 'I', 0x132: 'IJ', 0x133: 'ij', 0x134: 'J', 0x135: 'j',
  0x136: 'K', 0x137: 'k', 0x139: 'L', 0x13A: 'l', 0x13B: 'L', 0x13C: 'l',
  0x13D: 'L', 0x13E: 'l', 0x143: 'N', 0x144: 'n', 0x145: 'N', 0x146: 'n',
  0x147: 'N', 0x148: 'n', 0x14C: 'O', 0x14D: 'o', 0x14E: 'O', 0x14F: 'o',
  0x150: 'O', 0x151: 'o', 0x154: 'R', 0x155: 'r', 0x156: 'R', 0x157: 'r',
  0x158: 'R', 0x159: 'r', 0x15A: 'S', 0x15B: 's', 0x15C: 'S', 0x15D: 's',
  0x15E: 'S', 0x15F: 's', 0x160: 'S', 0x161: 's', 0x162: 'T', 0x163: 't',
  0x164: 'T', 0x165: 't', 0x168: 'U', 0x169: 'u', 0x16A: 'U', 0x16B: 'u',
  0x16C: 'U', 0x16D: 'u', 0x16E: 'U', 0x16F: 'u', 0x170: 'U', 0x171: 'u',
  0x172: 'U', 0x173: 'u', 0x174: 'W', 0x175: 'w', 0x176: 'Y', 0x177: 'y',
  0x178: 'Y', 0x179: 'Z', 0x17A: 'z', 0x17B: 'Z', 0x17C: 'z', 0x17D: 'Z',
  0x17E: 'z', 0x17F: 's', 0x1A0: 'O', 0x1A1: 'o', 0x1AF: 'U', 0x1B0: 'u',
  0x1C4: 'DZ', 0x1C5: 'Dz', 0x1C6: 'dz', 0x1C7: 'LJ', 0x1C8: 'Lj', 0x1C9: 'lj',
  0x1CA: 'NJ', 0x1CB: 'Nj', 0x1CC: 'nj', 0x1CD: 'A', 0x1CE: 'a', 0x1CF: 'I',
  0x1D0: 'i', 0x1D1: 'O', 0x1D2: 'o', 0x1D3: 'U', 0x1D4: 'u', 0x1D5: 'U',
  0x1D6: 'u', 0x1D7: 'U', 0x1D8: 'u', 0x1D9: 'U', 0x1DA: 'u', 0x1DB: 'U',
  0x1DC: 'u', 0x1DE: 'A', 0x1DF: 'a', 0x1E0: 'A', 0x1E1: 'a', 0x1E6: 'G',
  0x1E7: 'g', 0x1E8: 'K', 0x1E9: 'k', 0x1EA: 'O', 0x1EB: 'o', 0x1EC: 'O',
  0x1ED: 'o', 0x1F0: 'j', 0x1F1: 'DZ', 0x1F2: 'Dz', 0x1F3: 'dz', 0x1F4: 'G',
  0x1F5: 'g', 0x1F8: 'N', 0x1F9: 'n', 0x1FA: 'A', 0x1FB: 'a', 0x200: 'A',
  0x201: 'a', 0x202: 'A', 0x203: 'a', 0x204: 'E', 0x205: 'e', 0x206: 'E',
  0x207: 'e', 0x208: 'I', 0x209: 'i', 0x20A: 'I', 0x20B: 'i', 0x20C: 'O',
  0x20D: 'o', 0x20E: 'O', 0x20F: 'o', 0x210: 'R', 0x211: 'r', 0x212: 'R',
  0x213: 'r', 0x214: 'U', 0x215: 'u', 0x216: 'U', 0x217: 'u', 0x218: 'S',
  0x219: 's', 0x21A: 'T', 0x21B: 't', 0x21E: 'H', 0x21F: 'h', 0x226: 'A',
  0x227: 'a', 0x228: 'E', 0x229: 'e', 0x22A: 'O', 0x22B: 'o', 0x22C: 'O',
  0x22D: 'o', 0x22E: 'O', 0x22F: 'o', 0x230: 'O', 0x231: 'o', 0x232: 'Y',
  0x233: 'y', 0x1E00: 'A', 0x1E01: 'a', 0x1E02: 'B', 0x1E03: 'b', 0x1E04: 'B',
  0x1E05: 'b', 0x1E06: 'B', 0x1E07: 'b', 0x1E08: 'C', 0x1E09: 'c', 0x1E0A: 'D',
  0x1E0B: 'd', 0x1E0C: 'D', 0x1E0D: 'd', 0x1E0E: 'D', 0x1E0F: 'd', 0x1E10: 'D',
  0x1E11: 'd', 0x1E12: 'D', 0x1E13: 'd', 0x1E14: 'E', 0x1E15: 'e', 0x1E16: 'E',
  0x1E17: 'e', 0x1E18: 'E', 0x1E19: 'e', 0x1E1A: 'E', 0x1E1B: 'e', 0x1E1C: 'E',
  0x1E1D: 'e', 0x1E1E: 'F', 0x1E1F: 'f', 0x1E20: 'G', 0x1E21: 'g', 0x1E22: 'H',
  0x1E23: 'h', 0x1E24: 'H', 0x1E25: 'h', 0x1E26: 'H', 0x1E27: 'h', 0x1E28: 'H',
  0x1E29: 'h', 0x1E2A: 'H', 0x1E2B: 'h', 0x1E2C: 'I', 0x1E2D: 'i', 0x1E2E: 'I',
  0x1E2F: 'i', 0x1E30: 'K', 0x1E31: 'k', 0x1E32: 'K', 0x1E33: 'k', 0x1E34: 'K',
  0x1E35: 'k', 0x1E36: 'L', 0x1E37: 'l', 0x1E38: 'L', 0x1E39: 'l', 0x1E3A: 'L',
  0x1E3B: 'l', 0x1E3C: 'L', 0x1E3D: 'l', 0x1E3E: 'M', 0x1E3F: 'm', 0x1E40: 'M',
  0x1E41: 'm', 0x1E42: 'M', 0x1E43: 'm', 0x1E44: 'N', 0x1E45: 'n', 0x1E46: 'N',
  0x1E47: 'n', 0x1E48: 'N', 0x1E49: 'n', 0x1E4A: 'N', 0x1E4B: 'n', 0x1E4C: 'O',
  0x1E4D: 'o', 0x1E4E: 'O', 0x1E4F: 'o', 0x1E50: 'O', 0x1E51: 'o', 0x1E52: 'O',
  0x1E53: 'o', 0x1E54: 'P', 0x1E55: 'p', 0x1E56: 'P', 0x1E57: 'p', 0x1E58: 'R',
  0x1E59: 'r', 0x1E5A: 'R', 0x1E5B: 'r', 0x1E5C: 'R', 0x1E5D: 'r', 0x1E5E: 'R',
  0x1E5F: 'r', 0x1E60: 'S', 0x1E61: 's', 0x1E62: 'S', 0x1E63: 's', 0x1E64: 'S',
  0x1E65: 's', 0x1E66: 'S', 0x1E67: 's', 0x1E68: 'S', 0x1E69: 's', 0x1E6A: 'T',
  0x1E6B: 't', 0x1E6C: 'T', 0x1E6D: 't', 0x1E6E: 'T', 0x1E6F: 't', 0x1E70: 'T',
  0x1E71: 't', 0x1E72: 'U', 0x1E73: 'u', 0x1E74: 'U', 0x1E75: 'u', 0x1E76: 'U',
  0x1E77: 'u', 0x1E78: 'U', 0x1E79: 'u', 0x1E7A: 'U', 0x1E7B: 'u', 0x1E7C: 'V',
  0x1E7D: 'v', 0x1E7E: 'V', 0x1E7F: 'v', 0x1E80: 'W', 0x1E81: 'w', 0x1E82: 'W',
  0x1E83: 'w', 0x1E84: 'W', 0x1E85: 'w', 0x1E86: 'W', 0x1E87: 'w', 0x1E88: 'W',
  0x1E89: 'w', 0x1E8A: 'X', 0x1E8B: 'x', 0x1E8C: 'X', 0x1E8D: 'x', 0x1E8E: 'Y',
  0x1E8F: 'y', 0x1E90: 'Z', 0x1E91: 'z', 0x1E92: 'Z', 0x1E93: 'z', 0x1E94: 'Z',
  0x1E95: 'z', 0x1E96: 'h', 0x1E97: 't', 0x1E98: 'w', 0x1E99: 'y', 0x1E9B: 's',
  0x1EA0: 'A', 0x1EA1: 'a', 0x1EA2: 'A', 0x1EA3: 'a', 0x1EA4: 'A', 0x1EA5: 'a',
  0x1EA6: 'A', 0x1EA7: 'a', 0x1EA8: 'A', 0x1EA9: 'a', 0x1EAA: 'A', 0x1EAB: 'a',
  0x1EAC: 'A', 0x1EAD: 'a', 0x1EAE: 'A', 0x1EAF: 'a', 0x1EB0: 'A', 0x1EB1: 'a',
  0x1EB2: 'A', 0x1EB3: 'a', 0x1EB4: 'A', 0x1EB5: 'a', 0x1EB6: 'A', 0x1EB7: 'a',
  0x1EB8: 'E', 0x1EB9: 'e', 0x1EBA: 'E', 0x1EBB: 'e', 0x1EBC: 'E', 0x1EBD: 'e',
  0x1EBE: 'E', 0x1EBF: 'e', 0x1EC0: 'E', 0x1EC1: 'e', 0x1EC2: 'E', 0x1EC3: 'e',
  0x1EC4: 'E', 0x1EC5: 'e', 0x1EC6: 'E', 0x1EC7: 'e', 0x1EC8: 'I', 0x1EC9: 'i',
  0x1ECA: 'I', 0x1ECB: 'i', 0x1ECC: 'O', 0x1ECD: 'o', 0x1ECE: 'O', 0x1ECF: 'o',
  0x1ED0: 'O', 0x1ED1: 'o', 0x1ED2: 'O', 0x1ED3: 'o', 0x1ED4: 'O', 0x1ED5: 'o',
  0x1ED6: 'O', 0x1ED7: 'o', 0x1ED8: 'O', 0x1ED9: 'o', 0x1EDA: 'O', 0x1EDB: 'o',
  0x1EDC: 'O', 0x1EDD: 'o', 0x1EDE: 'O', 0x1EDF: 'o', 0x1EE0: 'O', 0x1EE1: 'o',
  0x1EE2: 'O', 0x1EE3: 'o', 0x1EE4: 'U', 0x1EE5: 'u', 0x1EE6: 'U', 0x1EE7: 'u',
  0x1EE8: 'U', 0x1EE9: 'u', 0x1EEA: 'U', 0x1EEB: 'u', 0x1EEC: 'U', 0x1EED: 'u',
  0x1EEE: 'U', 0x1EEF: 'u', 0x1EF0: 'U', 0x1EF1: 'u', 0x1EF2: 'Y', 0x1EF3: 'y',
  0x1EF4: 'Y', 0x1EF5: 'y', 0x1EF6: 'Y', 0x1EF7: 'y', 0x1EF8: 'Y', 0x1EF9: 'y',
};

const Map<int, String> _modifierFold = <int, String>{
  0xB2: '2', 0xB3: '3', 0xB9: '1', 0x2B0: 'h', 0x2B2: 'j', 0x2B3: 'r',
  0x2B7: 'w', 0x2B8: 'y', 0x2D8: ' ', 0x2D9: ' ', 0x2DA: ' ', 0x2DB: ' ',
  0x2DC: ' ', 0x2DD: ' ', 0x2E1: 'l', 0x2E2: 's', 0x2E3: 'x', 0x1D2C: 'A',
  0x1D2E: 'B', 0x1D30: 'D', 0x1D31: 'E', 0x1D33: 'G', 0x1D34: 'H', 0x1D35: 'I',
  0x1D36: 'J', 0x1D37: 'K', 0x1D38: 'L', 0x1D39: 'M', 0x1D3A: 'N', 0x1D3C: 'O',
  0x1D3E: 'P', 0x1D3F: 'R', 0x1D40: 'T', 0x1D41: 'U', 0x1D42: 'W', 0x1D43: 'a',
  0x1D47: 'b', 0x1D48: 'd', 0x1D49: 'e', 0x1D4D: 'g', 0x1D4F: 'k', 0x1D50: 'm',
  0x1D52: 'o', 0x1D56: 'p', 0x1D57: 't', 0x1D58: 'u', 0x1D5B: 'v', 0x1D62: 'i',
  0x1D63: 'r', 0x1D64: 'u', 0x1D65: 'v', 0x2071: 'i', 0x207F: 'n', 0x2090: 'a',
  0x2091: 'e', 0x2092: 'o', 0x2093: 'x', 0x2095: 'h', 0x2096: 'k', 0x2097: 'l',
  0x2098: 'm', 0x2099: 'n', 0x209A: 'p', 0x209B: 's', 0x209C: 't', 0x2100: 'a/c',
  0x2101: 'a/s', 0x2102: 'C', 0x2105: 'c/o', 0x2106: 'c/u', 0x210A: 'g', 0x210B: 'H',
  0x210C: 'H', 0x210D: 'H', 0x210E: 'h', 0x2110: 'I', 0x2111: 'I', 0x2112: 'L',
  0x2113: 'l', 0x2115: 'N', 0x2116: 'No', 0x2119: 'P', 0x211A: 'Q', 0x211B: 'R',
  0x211C: 'R', 0x211D: 'R', 0x2120: 'SM', 0x2121: 'TEL', 0x2122: 'TM', 0x2124: 'Z',
  0x2128: 'Z', 0x212A: 'K', 0x212B: 'A', 0x212C: 'B', 0x212D: 'C', 0x212F: 'e',
  0x2130: 'E', 0x2131: 'F', 0x2133: 'M', 0x2134: 'o', 0x2139: 'i', 0x213B: 'FAX',
  0x2145: 'D', 0x2146: 'd', 0x2147: 'e', 0x2148: 'i', 0x2149: 'j', 0x2C7C: 'j',
  0x2C7D: 'V', 0xFE50: ',', 0xFE52: '.', 0xFE54: ';', 0xFE55: ':', 0xFE56: '?',
  0xFE57: '!', 0xFE59: '(', 0xFE5A: ')', 0xFE5B: '{', 0xFE5C: '}', 0xFE5F: '#',
  0xFE60: '&', 0xFE61: '*', 0xFE62: '+', 0xFE63: '-', 0xFE64: '<', 0xFE65: '>',
  0xFE66: '=', 0xFE68: '\\', 0xFE69: '\$', 0xFE6A: '%', 0xFE6B: '@', 0x1F100: '0.',
  0x1F101: '0,', 0x1F102: '1,', 0x1F103: '2,', 0x1F104: '3,', 0x1F105: '4,', 0x1F106: '5,',
  0x1F107: '6,', 0x1F108: '7,', 0x1F109: '8,', 0x1F10A: '9,', 0x1F110: '(A)', 0x1F111: '(B)',
  0x1F112: '(C)', 0x1F113: '(D)', 0x1F114: '(E)', 0x1F115: '(F)', 0x1F116: '(G)', 0x1F117: '(H)',
  0x1F118: '(I)', 0x1F119: '(J)', 0x1F11A: '(K)', 0x1F11B: '(L)', 0x1F11C: '(M)', 0x1F11D: '(N)',
  0x1F11E: '(O)', 0x1F11F: '(P)', 0x1F120: '(Q)', 0x1F121: '(R)', 0x1F122: '(S)', 0x1F123: '(T)',
  0x1F124: '(U)', 0x1F125: '(V)', 0x1F126: '(W)', 0x1F127: '(X)', 0x1F128: '(Y)', 0x1F129: '(Z)',
  0x1F12B: 'C', 0x1F12C: 'R', 0x1F12D: 'CD', 0x1F12E: 'WZ', 0x1F130: 'A', 0x1F131: 'B',
  0x1F132: 'C', 0x1F133: 'D', 0x1F134: 'E', 0x1F135: 'F', 0x1F136: 'G', 0x1F137: 'H',
  0x1F138: 'I', 0x1F139: 'J', 0x1F13A: 'K', 0x1F13B: 'L', 0x1F13C: 'M', 0x1F13D: 'N',
  0x1F13E: 'O', 0x1F13F: 'P', 0x1F140: 'Q', 0x1F141: 'R', 0x1F142: 'S', 0x1F143: 'T',
  0x1F144: 'U', 0x1F145: 'V', 0x1F146: 'W', 0x1F147: 'X', 0x1F148: 'Y', 0x1F149: 'Z',
  0x1F14A: 'HV', 0x1F14B: 'MV', 0x1F14C: 'SD', 0x1F14D: 'SS', 0x1F14E: 'PPV', 0x1F14F: 'WC',
  0x1F16A: 'MC', 0x1F16B: 'MD', 0x1F16C: 'MR', 0x1F190: 'DJ',
};

const Map<int, String> _confusableFold = <int, String>{
  0xD8: 'O', 0xDF: 'ss', 0xF8: 'o', 0x111: 'd', 0x127: 'h', 0x131: 'i',
  0x142: 'l', 0x14B: 'n', 0x166: 'T', 0x167: 't', 0x192: 'f', 0x1AB: 't',
  0x1AC: 'T', 0x1AD: 't', 0x251: 'a', 0x261: 'g', 0x262: 'G', 0x26A: 'I',
  0x274: 'N', 0x275: 'o', 0x278: 'o', 0x280: 'R', 0x287: 't', 0x288: 't',
  0x28F: 'Y', 0x299: 'B', 0x29C: 'H', 0x29F: 'L', 0x391: 'A', 0x392: 'B',
  0x395: 'E', 0x396: 'Z', 0x397: 'H', 0x398: 'O', 0x399: 'I', 0x39A: 'K',
  0x39C: 'M', 0x39D: 'N', 0x39F: 'O', 0x3A0: 'N', 0x3A1: 'P', 0x3A3: 'E',
  0x3A4: 'T', 0x3A5: 'Y', 0x3A7: 'X', 0x3A9: 'W', 0x3B1: 'a', 0x3B2: 'b',
  0x3B3: 'r', 0x3B5: 'e', 0x3B8: 'o', 0x3B9: 'i', 0x3BA: 'k', 0x3BC: 'u',
  0x3BD: 'v', 0x3BF: 'o', 0x3C0: 'n', 0x3C1: 'p', 0x3C3: 'o', 0x3C4: 't',
  0x3C5: 'u', 0x3C7: 'x', 0x3C9: 'w', 0x405: 'S', 0x406: 'I', 0x408: 'J',
  0x410: 'A', 0x412: 'B', 0x415: 'E', 0x417: '3', 0x41A: 'K', 0x41C: 'M',
  0x41D: 'H', 0x41E: 'O', 0x420: 'P', 0x421: 'C', 0x422: 'T', 0x423: 'Y',
  0x425: 'X', 0x42F: 'R', 0x430: 'a', 0x432: 'b', 0x435: 'e', 0x43A: 'k',
  0x43C: 'm', 0x43D: 'h', 0x43E: 'o', 0x43F: 'n', 0x440: 'p', 0x441: 'c',
  0x442: 't', 0x443: 'y', 0x445: 'x', 0x455: 's', 0x456: 'i', 0x458: 'j',
  0x4E8: 'O', 0x4E9: 'o', 0x531: 'A', 0x532: 'B', 0x535: 'E', 0x537: 'E',
  0x53B: 'I', 0x53C: 'K', 0x53D: 'X', 0x53E: 'O', 0x53F: 'K', 0x540: 'H',
  0x541: 'J', 0x542: 'N', 0x543: 'J', 0x544: 'M', 0x545: 'Y', 0x546: 'N',
  0x547: '2', 0x548: 'O', 0x549: '9', 0x54A: 'P', 0x54B: '9', 0x54C: 'N',
  0x54D: 'U', 0x54E: 'V', 0x54F: 'T', 0x550: 'R', 0x555: 'O', 0x556: 'F',
  0x561: 'a', 0x565: 'e', 0x569: 'j', 0x56B: 'i', 0x56C: 'k', 0x56D: 'x',
  0x56E: 'o', 0x56F: 'k', 0x570: 'h', 0x571: 'j', 0x572: 'n', 0x573: 'j',
  0x574: 'm', 0x575: 'j', 0x576: 'n', 0x577: '2', 0x578: 'o', 0x579: '9',
  0x57A: 'p', 0x57B: '9', 0x57C: 'n', 0x57D: 'u', 0x57E: 'v', 0x57F: 't',
  0x580: 'r', 0x581: 'g', 0x582: 'w', 0x583: 'p', 0x584: 'q', 0x585: 'o',
  0x586: 'f', 0x13A0: 'D', 0x13A2: 'I', 0x13AA: 'A', 0x13AC: 'E', 0x13AD: 'H',
  0x13AE: 'H', 0x13AF: 'H', 0x13B0: 'H', 0x13B1: 'H', 0x13B2: 'H', 0x13B3: 'W',
  0x13B4: 'W', 0x13B5: 'W', 0x13B6: 'W', 0x13B7: 'W', 0x13B8: 'W', 0x13B9: 'W',
  0x13BA: 'W', 0x13BB: 'W', 0x13BC: 'W', 0x13BD: 'W', 0x13BE: 'W', 0x13BF: 'W',
  0x13C0: 'L', 0x13C1: 'N', 0x13C2: 'H', 0x13C3: 'Z', 0x13C4: 'O', 0x13C5: 'V',
  0x13C6: 'G', 0x13C7: 'S', 0x13C8: 'D', 0x13C9: 'V', 0x13CA: 'U', 0x13CB: 'P',
  0x13CC: 'U', 0x13CD: 'S', 0x13CE: 'S', 0x13CF: 'I', 0x13D0: 'S', 0x13D1: 'S',
  0x13D2: 'S', 0x13D3: 'S', 0x13D4: 'W', 0x13D5: 'S', 0x13D6: 'T', 0x13D7: 'D',
  0x13D8: 'T', 0x13D9: 'D', 0x13DA: 'S', 0x13DB: 'S', 0x13DC: 'D', 0x13DD: 'L',
  0x13DE: 'L', 0x13DF: 'C', 0x13E0: 'G', 0x13E1: 'Q', 0x13E2: 'P', 0x13E3: 'G',
  0x13E4: 'S', 0x13E5: 'S', 0x13E6: 'S', 0x13E7: 'S', 0x13E8: 'S', 0x13E9: 'W',
  0x13EA: 'W', 0x13EB: 'W', 0x13EC: 'W', 0x13ED: 'W', 0x13EE: 'W', 0x13EF: 'Y',
  0x13F0: 'Y', 0x13F1: 'Y', 0x13F2: 'Y', 0x13F3: 'Y', 0x13F4: 'Y', 0x13F5: 'Y',
  0x13F6: 'Y', 0x13F7: 'Y', 0x13F8: 'Y', 0x13F9: 'Y', 0x13FA: 'Y', 0x13FB: 'Y',
  0x13FC: 'Y', 0x13FD: 'Y', 0x13FE: 'Y', 0x13FF: 'Y', 0x1D00: 'A', 0x1D01: 'B',
  0x1D04: 'C', 0x1D05: 'D', 0x1D07: 'E', 0x1D0A: 'J', 0x1D0B: 'K', 0x1D0D: 'M',
  0x1D0F: 'O', 0x1D18: 'P', 0x1D1B: 'T', 0x1D1C: 'U', 0x1D20: 'V', 0x1D21: 'W',
  0x1D22: 'Z', 0xA730: 'F', 0xA731: 'S', 0xA7AF: 'Q', 0xFB00: 'ff', 0xFB01: 'fi',
  0xFB02: 'fl', 0xFB03: 'ffi', 0xFB04: 'ffl', 0xFB05: 'st', 0xFB06: 'st', 0xFF10: '0',
};

const Map<String, int> _namedEntities = <String, int>{
  'AMP': 0x26, 'Aacute': 0xC1, 'Abreve': 0x102, 'Acirc': 0xC2, 'Afr': 0x1D504,
  'Agrave': 0xC0, 'Amacr': 0x100, 'Aogon': 0x104, 'Aopf': 0x1D538, 'Aring': 0xC5,
  'Ascr': 0x1D49C, 'Atilde': 0xC3, 'Auml': 0xC4, 'Bernoullis': 0x212C, 'Bfr': 0x1D505,
  'Bopf': 0x1D539, 'Breve': 0x2D8, 'Bscr': 0x212C, 'Cacute': 0x106, 'CapitalDifferentialD': 0x2145,
  'Cayleys': 0x212D, 'Ccaron': 0x10C, 'Ccedil': 0xC7, 'Ccirc': 0x108, 'Cdot': 0x10A,
  'Cedilla': 0xB8, 'Cfr': 0x212D, 'Colone': 0x2A74, 'Copf': 0x2102, 'Cscr': 0x1D49E,
  'DD': 0x2145, 'Dcaron': 0x10E, 'Dfr': 0x1D507, 'DiacriticalAcute': 0xB4, 'DiacriticalDot': 0x2D9,
  'DiacriticalDoubleAcute': 0x2DD, 'DiacriticalGrave': 0x60, 'DiacriticalTilde': 0x2DC, 'DifferentialD': 0x2146, 'Dopf': 0x1D53B,
  'Dot': 0xA8, 'DoubleDot': 0xA8, 'Dscr': 0x1D49F, 'Eacute': 0xC9, 'Ecaron': 0x11A,
  'Ecirc': 0xCA, 'Edot': 0x116, 'Efr': 0x1D508, 'Egrave': 0xC8, 'Emacr': 0x112,
  'Eogon': 0x118, 'Eopf': 0x1D53C, 'Equal': 0x2A75, 'Escr': 0x2130, 'Euml': 0xCB,
  'ExponentialE': 0x2147, 'Ffr': 0x1D509, 'Fopf': 0x1D53D, 'Fouriertrf': 0x2131, 'Fscr': 0x2131,
  'GT': 0x3E, 'Gbreve': 0x11E, 'Gcedil': 0x122, 'Gcirc': 0x11C, 'Gdot': 0x120,
  'Gfr': 0x1D50A, 'Gopf': 0x1D53E, 'Gscr': 0x1D4A2, 'Hat': 0x5E, 'Hcirc': 0x124,
  'Hfr': 0x210C, 'HilbertSpace': 0x210B, 'Hopf': 0x210D, 'Hscr': 0x210B, 'IJlig': 0x132,
  'Iacute': 0xCD, 'Icirc': 0xCE, 'Idot': 0x130, 'Ifr': 0x2111, 'Igrave': 0xCC,
  'Im': 0x2111, 'Imacr': 0x12A, 'ImaginaryI': 0x2148, 'Iogon': 0x12E, 'Iopf': 0x1D540,
  'Iscr': 0x2110, 'Itilde': 0x128, 'Iuml': 0xCF, 'Jcirc': 0x134, 'Jfr': 0x1D50D,
  'Jopf': 0x1D541, 'Jscr': 0x1D4A5, 'Kcedil': 0x136, 'Kfr': 0x1D50E, 'Kopf': 0x1D542,
  'Kscr': 0x1D4A6, 'LT': 0x3C, 'Lacute': 0x139, 'Laplacetrf': 0x2112, 'Lcaron': 0x13D,
  'Lcedil': 0x13B, 'Lfr': 0x1D50F, 'Lopf': 0x1D543, 'Lscr': 0x2112, 'MediumSpace': 0x205F,
  'Mellintrf': 0x2133, 'Mfr': 0x1D510, 'Mopf': 0x1D544, 'Mscr': 0x2133, 'Nacute': 0x143,
  'Ncaron': 0x147, 'Ncedil': 0x145, 'Nfr': 0x1D511, 'NonBreakingSpace': 0xA0, 'Nopf': 0x2115,
  'NotEqual': 0x2260, 'NotGreater': 0x226F, 'NotLess': 0x226E, 'Nscr': 0x1D4A9, 'Ntilde': 0xD1,
  'Oacute': 0xD3, 'Ocirc': 0xD4, 'Odblac': 0x150, 'Ofr': 0x1D512, 'Ograve': 0xD2,
  'Omacr': 0x14C, 'Oopf': 0x1D546, 'Oscr': 0x1D4AA, 'Otilde': 0xD5, 'Ouml': 0xD6,
  'OverBar': 0x203E, 'Pfr': 0x1D513, 'Poincareplane': 0x210C, 'Popf': 0x2119, 'Pscr': 0x1D4AB,
  'QUOT': 0x22, 'Qfr': 0x1D514, 'Qopf': 0x211A, 'Qscr': 0x1D4AC, 'Racute': 0x154,
  'Rcaron': 0x158, 'Rcedil': 0x156, 'Re': 0x211C, 'Rfr': 0x211C, 'Ropf': 0x211D,
  'Rscr': 0x211B, 'Sacute': 0x15A, 'Scaron': 0x160, 'Scedil': 0x15E, 'Scirc': 0x15C,
  'Sfr': 0x1D516, 'Sopf': 0x1D54A, 'Sscr': 0x1D4AE, 'TRADE': 0x2122, 'Tcaron': 0x164,
  'Tcedil': 0x162, 'Tfr': 0x1D517, 'ThinSpace': 0x2009, 'Topf': 0x1D54B, 'Tscr': 0x1D4AF,
  'Uacute': 0xDA, 'Ubreve': 0x16C, 'Ucirc': 0xDB, 'Udblac': 0x170, 'Ufr': 0x1D518,
  'Ugrave': 0xD9, 'Umacr': 0x16A, 'UnderBar': 0x5F, 'Uogon': 0x172, 'Uopf': 0x1D54C,
  'Uring': 0x16E, 'Uscr': 0x1D4B0, 'Utilde': 0x168, 'Uuml': 0xDC, 'VerticalLine': 0x7C,
  'VeryThinSpace': 0x200A, 'Vfr': 0x1D519, 'Vopf': 0x1D54D, 'Vscr': 0x1D4B1, 'Wcirc': 0x174,
  'Wfr': 0x1D51A, 'Wopf': 0x1D54E, 'Wscr': 0x1D4B2, 'Xfr': 0x1D51B, 'Xopf': 0x1D54F,
  'Xscr': 0x1D4B3, 'Yacute': 0xDD, 'Ycirc': 0x176, 'Yfr': 0x1D51C, 'Yopf': 0x1D550,
  'Yscr': 0x1D4B4, 'Yuml': 0x178, 'Zacute': 0x179, 'Zcaron': 0x17D, 'Zdot': 0x17B,
  'Zfr': 0x2128, 'Zopf': 0x2124, 'Zscr': 0x1D4B5, 'aacute': 0xE1, 'abreve': 0x103,
  'acirc': 0xE2, 'acute': 0xB4, 'afr': 0x1D51E, 'agrave': 0xE0, 'amacr': 0x101,
  'amp': 0x26, 'angst': 0xC5, 'aogon': 0x105, 'aopf': 0x1D552, 'apos': 0x27,
  'aring': 0xE5, 'ascr': 0x1D4B6, 'ast': 0x2A, 'atilde': 0xE3, 'auml': 0xE4,
  'bernou': 0x212C, 'bfr': 0x1D51F, 'bopf': 0x1D553, 'breve': 0x2D8, 'bscr': 0x1D4B7,
  'bsol': 0x5C, 'cacute': 0x107, 'ccaron': 0x10D, 'ccedil': 0xE7, 'ccirc': 0x109,
  'cdot': 0x10B, 'cedil': 0xB8, 'cfr': 0x1D520, 'circledS': 0x24C8, 'colon': 0x3A,
  'comma': 0x2C, 'commat': 0x40, 'complexes': 0x2102, 'copf': 0x1D554, 'cscr': 0x1D4B8,
  'dblac': 0x2DD, 'dcaron': 0x10F, 'dd': 0x2146, 'dfr': 0x1D521, 'die': 0xA8,
  'dollar': 0x24, 'dopf': 0x1D555, 'dot': 0x2D9, 'dscr': 0x1D4B9, 'eacute': 0xE9,
  'ecaron': 0x11B, 'ecirc': 0xEA, 'edot': 0x117, 'ee': 0x2147, 'efr': 0x1D522,
  'egrave': 0xE8, 'ell': 0x2113, 'emacr': 0x113, 'emsp': 0x2003, 'emsp13': 0x2004,
  'emsp14': 0x2005, 'ensp': 0x2002, 'eogon': 0x119, 'eopf': 0x1D556, 'equals': 0x3D,
  'escr': 0x212F, 'euml': 0xEB, 'excl': 0x21, 'expectation': 0x2130, 'exponentiale': 0x2147,
  'ffilig': 0xFB03, 'fflig': 0xFB00, 'ffllig': 0xFB04, 'ffr': 0x1D523, 'filig': 0xFB01,
  'fllig': 0xFB02, 'fopf': 0x1D557, 'fscr': 0x1D4BB, 'gacute': 0x1F5, 'gbreve': 0x11F,
  'gcirc': 0x11D, 'gdot': 0x121, 'gfr': 0x1D524, 'gopf': 0x1D558, 'grave': 0x60,
  'gscr': 0x210A, 'gt': 0x3E, 'hairsp': 0x200A, 'hamilt': 0x210B, 'hcirc': 0x125,
  'hellip': 0x2026, 'hfr': 0x1D525, 'hopf': 0x1D559, 'hscr': 0x1D4BD, 'iacute': 0xED,
  'icirc': 0xEE, 'ifr': 0x1D526, 'igrave': 0xEC, 'ii': 0x2148, 'ijlig': 0x133,
  'imacr': 0x12B, 'image': 0x2111, 'imagline': 0x2110, 'imagpart': 0x2111, 'incare': 0x2105,
  'integers': 0x2124, 'iogon': 0x12F, 'iopf': 0x1D55A, 'iscr': 0x1D4BE, 'itilde': 0x129,
  'iuml': 0xEF, 'jcirc': 0x135, 'jfr': 0x1D527, 'jopf': 0x1D55B, 'jscr': 0x1D4BF,
  'kcedil': 0x137, 'kfr': 0x1D528, 'kopf': 0x1D55C, 'kscr': 0x1D4C0, 'lacute': 0x13A,
  'lagran': 0x2112, 'lbrace': 0x7B, 'lbrack': 0x5B, 'lcaron': 0x13E, 'lcedil': 0x13C,
  'lcub': 0x7B, 'lfr': 0x1D529, 'lopf': 0x1D55D, 'lowbar': 0x5F, 'lpar': 0x28,
  'lscr': 0x1D4C1, 'lsqb': 0x5B, 'lt': 0x3C, 'macr': 0xAF, 'mfr': 0x1D52A,
  'midast': 0x2A, 'mldr': 0x2026, 'mopf': 0x1D55E, 'mscr': 0x1D4C2, 'nacute': 0x144,
  'naturals': 0x2115, 'nbsp': 0xA0, 'ncaron': 0x148, 'ncedil': 0x146, 'ne': 0x2260,
  'nfr': 0x1D52B, 'ngt': 0x226F, 'ngtr': 0x226F, 'nldr': 0x2025, 'nless': 0x226E,
  'nlt': 0x226E, 'nopf': 0x1D55F, 'nscr': 0x1D4C3, 'ntilde': 0xF1, 'num': 0x23,
  'numero': 0x2116, 'numsp': 0x2007, 'oS': 0x24C8, 'oacute': 0xF3, 'ocirc': 0xF4,
  'odblac': 0x151, 'ofr': 0x1D52C, 'ogon': 0x2DB, 'ograve': 0xF2, 'oline': 0x203E,
  'omacr': 0x14D, 'oopf': 0x1D560, 'order': 0x2134, 'orderof': 0x2134, 'ordf': 0xAA,
  'ordm': 0xBA, 'oscr': 0x2134, 'otilde': 0xF5, 'ouml': 0xF6, 'percnt': 0x25,
  'period': 0x2E, 'pfr': 0x1D52D, 'phmmat': 0x2133, 'planckh': 0x210E, 'plus': 0x2B,
  'popf': 0x1D561, 'primes': 0x2119, 'pscr': 0x1D4C5, 'puncsp': 0x2008, 'qfr': 0x1D52E,
  'qopf': 0x1D562, 'qscr': 0x1D4C6, 'quaternions': 0x210D, 'quest': 0x3F, 'quot': 0x22,
  'racute': 0x155, 'rationals': 0x211A, 'rbrace': 0x7D, 'rbrack': 0x5D, 'rcaron': 0x159,
  'rcedil': 0x157, 'rcub': 0x7D, 'real': 0x211C, 'realine': 0x211B, 'realpart': 0x211C,
  'reals': 0x211D, 'rfr': 0x1D52F, 'ring': 0x2DA, 'ropf': 0x1D563, 'rpar': 0x29,
  'rscr': 0x1D4C7, 'rsqb': 0x5D, 'sacute': 0x15B, 'scaron': 0x161, 'scedil': 0x15F,
  'scirc': 0x15D, 'semi': 0x3B, 'sfr': 0x1D530, 'sol': 0x2F, 'sopf': 0x1D564,
  'sscr': 0x1D4C8, 'strns': 0xAF, 'sup1': 0xB9, 'sup2': 0xB2, 'sup3': 0xB3,
  'tcaron': 0x165, 'tcedil': 0x163, 'tfr': 0x1D531, 'thinsp': 0x2009, 'tilde': 0x2DC,
  'topf': 0x1D565, 'trade': 0x2122, 'tscr': 0x1D4C9, 'uacute': 0xFA, 'ubreve': 0x16D,
  'ucirc': 0xFB, 'udblac': 0x171, 'ufr': 0x1D532, 'ugrave': 0xF9, 'umacr': 0x16B,
  'uml': 0xA8, 'uogon': 0x173, 'uopf': 0x1D566, 'uring': 0x16F, 'uscr': 0x1D4CA,
  'utilde': 0x169, 'uuml': 0xFC, 'verbar': 0x7C, 'vert': 0x7C, 'vfr': 0x1D533,
  'vopf': 0x1D567, 'vscr': 0x1D4CB, 'wcirc': 0x175, 'wfr': 0x1D534, 'wopf': 0x1D568,
  'wscr': 0x1D4CC, 'xfr': 0x1D535, 'xopf': 0x1D569, 'xscr': 0x1D4CD, 'yacute': 0xFD,
  'ycirc': 0x177, 'yfr': 0x1D536, 'yopf': 0x1D56A, 'yscr': 0x1D4CE, 'yuml': 0xFF,
  'zacute': 0x17A, 'zcaron': 0x17E, 'zdot': 0x17C, 'zeetrf': 0x2128, 'zfr': 0x1D537,
  'zopf': 0x1D56B, 'zscr': 0x1D4CF,
};
// dart format on

String _safeText(Object? value) {
  if (value == null) return '';
  final String text = value.toString().trim();
  if (text.isEmpty) return '';
  // 显示层最后一道: 凭据形状的值永不回显 (#303 已脱敏, 这里防旧 Hub/直连数据)。
  if (_isSecretShaped(text)) return '[redacted]';
  // 过长文本截断, 防把整段日志/令牌塞进紧凑行。
  return text.length > 64 ? '${text.substring(0, 64)}…' : text;
}

/// B1.1 规范化: degraded 仅 false/"false"/0/"0"/null/缺失/空串
/// (含纯空白与大小写变体) 为未降级, 其余任何形状一律降级。
bool _isDegradedFlag(Object? value) {
  if (value == null || value == false) return false;
  if (value is num) return value != 0;
  if (value is String) {
    final String text = value.trim().toLowerCase();
    return !(text.isEmpty || text == 'false' || text == '0');
  }
  return true;
}

/// B1.1/M2 规范化: error 仅 false/null/空串/纯空白为无错误,
/// 其余非空形状 (含 0/[]/{}/"false") 一律降级, fail-closed。
bool _hasError(Object? value) {
  if (value == null || value == false) return false;
  if (value is String) return value.trim().isNotEmpty;
  return true;
}

double? _safeNum(Object? value) {
  if (value is num) {
    final double d = value.toDouble();
    return (d.isNaN || d.isInfinite) ? null : d;
  }
  if (value is String) {
    final double? d = double.tryParse(value.trim());
    if (d == null || d.isNaN || d.isInfinite) return null;
    return d;
  }
  return null;
}

DateTime? _safeTime(Object? value) {
  if (value is! String || value.trim().isEmpty) return null;
  return DateTime.tryParse(value.trim());
}

/// 解析 GET /dispatch/quota 响应为逐账号显示行。
/// 响应形状不对 (非 Map / snapshots 非 List) 返回空表, 不抛错不编数。
/// 排序 agent_id -> account_ref, 与 #303 snapshots 顺序口径一致;
/// 同成员多账号逐行保留, 永不合并。
List<QuotaSnapshotView> parseQuotaSnapshots(Object? payload) {
  if (payload is! Map) return const <QuotaSnapshotView>[];
  final Object? raw = payload['snapshots'];
  if (raw is! List) return const <QuotaSnapshotView>[];
  final List<QuotaSnapshotView> out = <QuotaSnapshotView>[];
  for (final Object? item in raw) {
    if (item is! Map) continue;
    out.add(_parseOne(item));
  }
  out.sort((QuotaSnapshotView a, QuotaSnapshotView b) {
    final int byAgent = a.agentId.compareTo(b.agentId);
    return byAgent != 0 ? byAgent : a.accountRef.compareTo(b.accountRef);
  });
  return out;
}

/// 按成员分组 (只分组不合并数值); 无快照的成员不在表里, 显示层不显。
Map<String, List<QuotaSnapshotView>> quotaByAgent(
    List<QuotaSnapshotView> views) {
  final Map<String, List<QuotaSnapshotView>> out =
      <String, List<QuotaSnapshotView>>{};
  for (final QuotaSnapshotView view in views) {
    if (view.agentId.isEmpty) continue;
    out.putIfAbsent(view.agentId, () => <QuotaSnapshotView>[]).add(view);
  }
  return out;
}

QuotaSnapshotView _parseOne(Map<dynamic, dynamic> item) {
  final String rawStatus =
      (item['status']?.toString() ?? '').trim().toLowerCase();
  final bool degradedFlag = _isDegradedFlag(item['degraded']);
  final bool hasError = _hasError(item['error']);
  // B1.3: 任一文本字段 secret-shaped 整行降级 (脱敏在 _safeText)。
  final bool secretShaped = _isSecretShaped(item['agent_id']) ||
      _isSecretShaped(item['account_ref']) ||
      _isSecretShaped(item['provider']) ||
      _isSecretShaped(item['source']) ||
      _isSecretShaped(item['unit']);

  double? ratio = _safeNum(item['remaining_ratio']);
  if (ratio != null && (ratio < 0 || ratio > 1)) ratio = null;
  double? remaining = _safeNum(item['remaining']);
  if (remaining != null && remaining < 0) remaining = null;
  double? limit = _safeNum(item['limit']);
  if (limit != null && limit <= 0) limit = null;

  // 数据不一致按降级 (与 #303 _view 同口径): 不显数字, 不挑一边信。
  bool inconsistent = false;
  // B2.2: 金额上界 #303 MAX_AMOUNT=1e15, 超限降级。
  if ((remaining != null && remaining > 1e15) ||
      (limit != null && limit > 1e15)) {
    inconsistent = true;
  }
  if (remaining != null && limit != null) {
    if (remaining > limit) inconsistent = true;
    if (ratio != null && (ratio - remaining / limit).abs() > 0.01) {
      inconsistent = true;
    }
  }
  if (rawStatus == 'exhausted' && remaining != null && remaining > 0) {
    inconsistent = true;
  }
  // B1.2: exhausted 无 remaining 依据时 ratio>0.01 自相矛盾降级;
  // remaining==0 时金额权威 (B2.1e), ratio 由派生覆盖不降级
  // (有 limit 时差值路径已在上面判不一致)。
  if (rawStatus == 'exhausted' &&
      remaining == null &&
      ratio != null &&
      ratio > 0.01) {
    inconsistent = true;
  }

  final QuotaDisplayStatus status;
  if (degradedFlag || hasError || inconsistent || secretShaped) {
    status = QuotaDisplayStatus.degraded;
  } else if (rawStatus == 'stale') {
    // stale 不升格: remaining=0 也保持 stale 清数字。
    status = QuotaDisplayStatus.stale;
  } else if (rawStatus == 'degraded') {
    status = QuotaDisplayStatus.degraded;
  } else if (rawStatus == 'fresh' || rawStatus == 'exhausted') {
    // B2.1 金额权威派生 (对齐 #303 effective_ratio)。
    if (remaining != null && remaining == 0) {
      status = QuotaDisplayStatus.exhausted;
      ratio = 0;
    } else if (remaining == null && ratio == null) {
      // fresh/exhausted 无任何数字依据 -> unknown, 不显可信标签。
      status = QuotaDisplayStatus.unknown;
    } else if (remaining == null && ratio == 0) {
      // #303: 无 remaining 时 ratio<=0 为 exhausted。
      status = QuotaDisplayStatus.exhausted;
    } else {
      status = rawStatus == 'fresh'
          ? QuotaDisplayStatus.fresh
          : QuotaDisplayStatus.exhausted;
      // remaining>0 无 limit 且 ratio==0: 百分比未知, 不显假 0%。
      if (remaining != null && remaining > 0 && limit == null && ratio == 0) {
        ratio = null;
      }
    }
  } else {
    // unknown / 空 / 未知状态词一律未知, 不猜新鲜。
    status = QuotaDisplayStatus.unknown;
  }

  final bool shows = status == QuotaDisplayStatus.fresh ||
      status == QuotaDisplayStatus.exhausted;
  return QuotaSnapshotView(
    agentId: _safeText(item['agent_id']),
    accountRef: _safeText(item['account_ref']),
    provider: _safeText(item['provider']),
    source: _safeText(item['source']),
    status: status,
    // 不可信状态数字在解析层就清掉, widget 拿到也显不出来。
    ratio: shows ? ratio : null,
    remaining: shows ? remaining : null,
    limit: shows ? limit : null,
    unit: _safeText(item['unit']),
    resetAt: _safeTime(item['reset_at']),
    ageHours: _safeNum(item['age_hours']),
  );
}
