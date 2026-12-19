import 'dart:convert';

import 'l10n.dart';
import 'quota_attested_tables.dart';
import 'quota_fold_tables.dart';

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

/// B4.3/B5.2 单管线规范化 (筛查专用, 显示原文不改写), 镜像
/// #303 _normalize/_screen_variants (head b97eb5b):
/// 折叠 = NFKD 全量生成表 quotaNfkdFold (tool/
/// generate_quota_fold_tables.py 程序化生成, 审计缺口 0, 含
/// 数学 13 块/等宽块/序数符/圈字/罗马/全角) + 数学希腊区间
/// 算术 + _modifierFold + _confusableFold (镜像 #303 同形表
/// 含 Cherokee, 补希腊符号变体/词尾 sigma); 命名实体 =
/// HTML5 全集生成表 quotaHtml5Entities (diff 0, 含希腊族);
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

const String _greekCapitals = 'ΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡϴΣΤΥΦΧΨΩ';
const String _greekSmalls = 'αβγδεζηθικλμνξοπρςστυφχψω';

String? _foldRune(int r) {
  if (r == 0x3000 || r == 0x00A0 || (r >= 0x2000 && r <= 0x200A)) {
    return ' ';
  }
  // 数学希腊 5 块 x 58: 先折回希腊字母, 再走同形表 (β=b, γ=r)。
  // (数学字母 13 块含等宽块、圈字、罗马数字、全角、序数符
  // ª/º 均在 NFKD 全量生成表 quotaNfkdFold 内, B5.2。)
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
    // offset 25/51 (nabla/partial) 与 52-57 变体符号
    // (epsilon/theta/kappa/phi/rho/pi symbol) 不在此返回 null
    // 遮蔽生成表: 落到下方 NFKD 全量表, 变体经
    // 「数学变体 -> 普通希腊 εθκφρπ -> 同形 e/o/k/o/p/n」链
    // 折叠 (B6.2, 生成器审计覆盖数学希腊变体全集)。
  }
  return quotaNfkdFold[r] ?? _modifierFold[r] ?? _confusableFold[r];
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
    // HTML5 命名实体全集 (quotaHtml5Entities, 生成表 diff 0):
    // 最长匹配, 含希腊族与无分号旧形; 多字符值原样代入后折叠。
    s = s.replaceAllMapped(RegExp(r'&[A-Za-z][A-Za-z0-9]{0,32};?'), (Match m) {
      final String whole = m.group(0)!;
      for (int len = whole.length - 1; len >= 2; len--) {
        final String? v = quotaHtml5Entities[whole.substring(1, 1 + len)];
        if (v != null) return v + whole.substring(1 + len);
      }
      return whole;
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
  // 长低元音描述派生形 (strengthly 类 -ly/-ness/-less
  // 派生, 核描述且词形合规) 不作不透明值; 无后缀长低
  // 元音串仍拦。
  final bool descriptiveDerived = const <String>[
        'ly',
        'ness',
        'less',
        'ful',
        'ing',
        'ed',
        'er',
        'est'
      ].any(seg.toLowerCase().endsWith) &&
      !_suffixCoreOpaque(seg) &&
      !_opaqueWordPart(seg);
  return seg.length >= 10 &&
      RegExp(r'^[A-Za-z]+$').hasMatch(seg) &&
      _vowelRatio(seg) <= 0.15 &&
      !descriptiveDerived;
}

/// B5.1 不透明纯字母值判定 (显式绑定路径专用): 按英语词形
/// 结构判, 不查描述词表。描述性英语词 (banana/window/
/// required/policy/authentication) 词形合规放行; 不透明值
/// (jtdupmne/hoolsi/qwertyuiop/zxcvbnm/plokmijn/xqzvkw)
/// 命中键盘序列/无元音核/非法辅音簇/顺序字母/重复形/
/// 不规则大小写/词尾 -i 簇形。赋值/JSON/冒号路径不经此门
/// (显式绑定直接拦, 见 _proseBindingHit); 值形门
/// (_boundValue/_segmentValue) 只留给弱路径与数字形。
bool _keyboardSequence(String w) {
  if (w.length < 4) return false;
  const List<String> rows = <String>[
    'qwertyuiop',
    'asdfghjkl',
    'zxcvbnm',
  ];
  const List<String> cols = <String>[
    'qaz',
    'wsx',
    'edc',
    'rfv',
    'tgb',
    'yhn',
    'ujm',
    'ik',
    'ol',
    'p',
  ];
  final List<String> seqs = <String>[
    for (final String row in rows) ...<String>[
      row,
      row.split('').reversed.join(),
    ],
    cols.join(),
    cols.reversed.join(),
    cols.map((String c) => c.split('').reversed.join()).join(),
    cols.reversed.map((String c) => c.split('').reversed.join()).join(),
  ];
  return seqs.any((String seq) => seq.contains(w));
}

const Set<String> _legalOnsets = <String>{
  'bl',
  'br',
  'cl',
  'cr',
  'dr',
  'dw',
  'fl',
  'fr',
  'gl',
  'gr',
  'kl',
  'kr',
  'pl',
  'pr',
  'tr',
  'tw',
  'sc',
  'sk',
  'sl',
  'sm',
  'sn',
  'sp',
  'st',
  'sw',
  'sh',
  'ch',
  'th',
  'wh',
  'ph',
  'gh',
  'kh',
  'rh',
  'qu',
  'gu',
  'gn',
  'kn',
  'wr',
  'ps',
  'pn',
  'mn',
  'chr',
  'sch',
  'scr',
  'spl',
  'spr',
  'str',
  'squ',
  'thr',
  'shr',
  'scl',
  'skl',
  'phr',
  'sph',
};
const Set<String> _legalCodas = <String>{
  'ch',
  'sh',
  'th',
  'ng',
  'ck',
  'nd',
  'nt',
  'nk',
  'mp',
  'ld',
  'lt',
  'lp',
  'lk',
  'lf',
  'lm',
  'ln',
  'ls',
  'lz',
  'rd',
  'rt',
  'rk',
  'rp',
  'rm',
  'rn',
  'rl',
  'rs',
  'st',
  'sk',
  'sp',
  'ft',
  'pt',
  'kt',
  'ct',
  'ps',
  'ts',
  'ks',
  'ws',
  'wn',
  'nth',
  'thm',
  'ngth',
  'ngths',
  'xth',
  'xths',
  'lch',
  'lsh',
  'rch',
  'rsh',
  'mpt',
  'nct',
  'rst',
  'lpt',
  'rpt',
  'skt',
  'lfth',
  'lfths',
  'ngsts',
  'rrh',
  'lth',
  'rth',
  'mth',
  'lths',
  'rths',
  // B6.1 coda 结构补全 (英语音节尾簇整族, 非逐词):
  // 双写辅音尾、-cs 学科/复数尾、-tch/-nch、-pth/-dth/-fth、
  // -gh、-xt、-sm、-mb/-mn、-rb/-rf/-lb、-ndth。
  'bb',
  'dd',
  'ff',
  'gg',
  'll',
  'mm',
  'nn',
  'pp',
  'rr',
  'ss',
  'tt',
  'zz',
  'cs',
  'tch',
  'nch',
  'pth',
  'dth',
  'fth',
  'gh',
  'xt',
  'sm',
  'mb',
  'mn',
  'rb',
  'rf',
  'lb',
  'ndth',
};

/// B7.1 簇生成代数 (单一规范化管线): _legalOnsets/_legalCodas
/// 降为生成基元 (静音 onset kn/gn/ps/pn/mn、thm/sm 类不可
/// 生成的正字法残留), 判定由 grapheme 分词 + 响度/附属
/// 生成规则承载, 不再逐词尾枚举。th/ph 尾由合法前簇生成
/// (wth/rmth/mph/lph), x 尾生成 (nx/lx), ld 尾生成
/// (r+ld), st 尾生成 (ng+st), 中段簇按生成 coda+生成
/// onset 分割 (asthma sthm = st+hm / s+thm)。
List<String> _graphemes(String c) {
  const List<String> multi = <String>[
    'tch',
    'ch',
    'sh',
    'th',
    'ph',
    'gh',
    'ck',
    'ng',
    'qu',
    'wh',
    'kh',
    'rh',
  ];
  final List<String> out = <String>[];
  int i = 0;
  while (i < c.length) {
    String? hit;
    for (final String g in multi) {
      if (c.startsWith(g, i)) {
        hit = g;
        break;
      }
    }
    if (hit != null) {
      out.add(hit);
      i += hit.length;
    } else {
      out.add(c[i]);
      i += 1;
    }
  }
  return out;
}

/// 响音响度: glide w/y > liquid l/r > nasal m/n/ng。
int _sonorantRank(String g) {
  if (g == 'w' || g == 'y') return 5;
  if (g == 'l' || g == 'r') return 4;
  if (g == 'm' || g == 'n' || g == 'ng') return 3;
  return 0;
}

bool _isFricative(String g) => const <String>{
      'f',
      'v',
      's',
      'z',
      'th',
      'ph',
      'gh',
      'sh',
      'h',
      'rh'
    }.contains(g);
bool _isStop(String g) => const <String>{
      'p',
      'b',
      't',
      'd',
      'k',
      'g',
      'c',
      'j',
      'ck',
      'ch',
      'qu'
    }.contains(g);
bool _isObstruent(String g) => _isFricative(g) || _isStop(g) || g == 'x';

/// 阻塞音核 + 附属 (appendix) 生成形: 单阻塞音 (rld 的 d、
/// wth 的 th、mph 的 ph、nx 的 x); fric+stop (st/sk/sp/ft/
/// xt); stop+t (pt/kt/ct/mpt 的 pt); stop+fric (ps/ts/ks/
/// cs/pth/dth); fric+th (fth/ghth); s+stop+t (skt);
/// stop+s+t (midst 的 dst、glimpse 的 mpst); 阻塞音+th
/// 附属 (ndth/lfth)。jt/kd/zv 类 stop+stop 非 t 尾不生成。
bool _obstruentCore(List<String> rem) {
  if (rem.isEmpty) return true;
  if (!rem.every(_isObstruent)) return false;
  if (rem.length == 1) return true;
  if (rem.length == 2) {
    final String a = rem[0];
    final String b = rem[1];
    if (b == 'th') return true; // th 附属: pth/dth/fth/ndth
    if (_isStop(a) && b == 'z') return true; // tz 附属整族 B8.3
    if (_isFricative(a) && _isStop(b)) return true; // st/sk/ft
    if (a == 'x' && _isStop(b)) return true; // xt
    if (b == 't' && const <String>{'p', 'k', 'c', 'b'}.contains(a)) {
      return true; // pt/kt/ct/bt, jt 接缝簇不生成 B8.3
    }
    if (_isStop(a) && (b == 's' || b == 'sh')) return true; // ps/ts/cs
    return false;
  }
  if (rem.length == 3) {
    // skt (s+stop+t) / dst (stop+s+t) 附属链。
    if (rem[2] == 't' &&
        ((rem[0] == 's' && _isStop(rem[1])) ||
            (_isStop(rem[0]) && rem[1] == 's'))) {
      return true;
    }
    return false;
  }
  return false;
}

bool _legalCoda(String c) {
  if (c.isEmpty || c.length == 1 || _legalCodas.contains(c)) {
    return true;
  }
  if (_obstruentLiquidCoda(c)) return true;
  // 复数/三单 -s 生成规则: 生成 coda + s 整族 (rlds/ngths/
  // months/fifths/sixths/warmths), 递归承载双附属 th+s。
  if (c.endsWith('s') && _legalCoda(c.substring(0, c.length - 1))) {
    return true;
  }
  // 双写辅音尾生成 (ss/ff/ll/pp/tt 等整族)。
  if (c.length == 2 && c[0] == c[1]) return true;
  final List<String> toks = _graphemes(c);
  if (toks.length == 1) return true; // 单 grapheme: ph/ng/ch/sh/th/gh
  // 响音前缀: 响度不升的 glide/liquid/nasal 序列
  // (rld 的 rl、rmth 的 rm、wl/lm/mn), 其后阻塞音核生成。
  int i = 0;
  int prevRank = 6;
  while (i < toks.length) {
    final int rank = _sonorantRank(toks[i]);
    if (rank == 0 || rank > prevRank) break;
    prevRank = rank;
    i++;
  }
  if (i == toks.length) return i >= 2; // 纯响音序列 coda
  if (i == 0 && toks.length < 2) return false;
  return _obstruentCore(toks.sublist(i));
}

/// onset 生成: [s] + 阻塞音/digraph 核 + [liquid/glide/
/// nasal] (scr/spl/str/sph/sch/thr/shr/phr、thm/hm 中段
/// 分割、sl/sm/sn/sw); 静音 onset 只留基元集 (kn/gn/ps/
/// pn/mn), stop+nasal 不生成 (km/jn 类仍非法)。
bool _legalOnset(String c) {
  if (c.isEmpty || c.length == 1 || _legalOnsets.contains(c)) {
    return true;
  }
  // y glide 尾 onset (slyer/dryer/tryer/spryer/flyer 类
  // y 词干 + 元音后缀): 去 y 后 onset 合法即生成。
  if (c.length >= 2 && c.endsWith('y')) {
    return _legalOnset(c.substring(0, c.length - 1));
  }
  final List<String> toks = _graphemes(c);
  // sq = s+qu onset 且 u 作元音核 (squash/squad/squint)。
  if (toks.length == 2 && toks[0] == 's' && toks[1] == 'q') return true;
  // ts onset: tsunami/tsetse/tsar 类借词形生成。
  if (toks.length == 2 && toks[0] == 't' && toks[1] == 's') return true;
  // sch onset 簇: schm/schn/schl/schw (schmaltz/schnapps/
  // schlep/schwa), s+ch 核 + m/n/l/r/w 尾生成 (B8.3)。
  if (toks.length == 3 &&
      toks[0] == 's' &&
      toks[1] == 'ch' &&
      const <String>{'m', 'n', 'l', 'r', 'w'}.contains(toks[2])) {
    return true;
  }
  int i = 0;
  bool sPrefix = false;
  if (toks.length > 1 && toks[0] == 's') {
    sPrefix = true;
    i = 1;
  }
  if (i >= toks.length) return false;
  final String core = toks[i];
  final bool coreOk = _isObstruent(core) ||
      (sPrefix && _sonorantRank(core) > 0 && core != 'ng');
  if (!coreOk) return false;
  final List<String> tail = toks.sublist(i + 1);
  if (tail.isEmpty) return sPrefix; // sc/sk/sp/st/sph/sch
  if (tail.length > 1) return false;
  final String t = tail[0];
  // liquid/glide 尾: bl/br/tr/tw/thr/phr/scr/str 类; vl/zl
  // onset 生成纳入 (vlog/vlogger/vlogs/vlogging/zloty,
  // B8.3), vr/zr/jl 不生成。
  if (t == 'l' || t == 'r' || t == 'w' || t == 'y') {
    if (t == 'l' && (core == 'v' || core == 'z')) return true;
    return const <String>{
      'p',
      'b',
      't',
      'd',
      'k',
      'g',
      'c',
      'f',
      'th',
      'sh',
      'ph',
      'ch',
      'qu',
      's',
    }.contains(core);
  }
  // nasal 尾只在 fricative/digraph 核后生成 (thm/hm/shm),
  // stop+nasal (km/tm/jn) 不生成, 中段靠 coda 侧分割。
  if (t == 'm' || t == 'n') return _isFricative(core);
  return false;
}

bool _opaqueWordPart(String part0, {bool endsI = true}) {
  if (part0.length < 2) return false;
  // 不规则大小写 (eIIQrXSFgJ/hOoLsI): 全大写/首大写/全小写
  // 以外的多次大小写跳变是不透明形; CamelCase 描述复合词
  // 由调用方先拆段逐段判。
  final bool hasUpper = RegExp(r'[A-Z]').hasMatch(part0);
  final bool hasLower = RegExp(r'[a-z]').hasMatch(part0);
  if (hasUpper && hasLower) {
    final bool capitalized = RegExp(r'^[A-Z][a-z]+$').hasMatch(part0);
    if (!capitalized) return true;
  }
  final String w = part0.toLowerCase();
  if (_keyboardSequence(w)) return true;
  if (RegExp(r'q(?!u)').hasMatch(w)) return true;
  if (w.length >= 3) {
    bool up = true;
    bool down = true;
    for (int i = 0; i + 1 < w.length; i++) {
      final int d = w.codeUnitAt(i + 1) - w.codeUnitAt(i);
      if (d != 1) up = false;
      if (d != -1) down = false;
    }
    if (up || down) return true;
  }
  if (RegExp(r'(.)\1\1').hasMatch(w)) return true;
  // 元音核 (aeiou; y 在辅音后且不在元音前作元音核, rhythm)。
  final List<List<int>> nuclei = <List<int>>[];
  const String vowels = 'aeiou';
  for (int i = 0; i < w.length; i++) {
    final String ch = w[i];
    final bool isVowel = vowels.contains(ch) ||
        (ch == 'y' &&
            i > 0 &&
            !vowels.contains(w[i - 1]) &&
            (i + 1 == w.length || !vowels.contains(w[i + 1])));
    if (!isVowel) continue;
    if (nuclei.isNotEmpty &&
        i == nuclei.last.last + 1 &&
        vowels.contains(ch) &&
        vowels.contains(w[nuclei.last.last])) {
      nuclei.last.add(i);
    } else {
      nuclei.add(<int>[i]);
    }
  }
  if (nuclei.isEmpty) return true;
  int prev = 0;
  for (int n = 0; n <= nuclei.length; n++) {
    final bool last = n == nuclei.length;
    final String cluster =
        last ? w.substring(prev) : w.substring(prev, nuclei[n].first);
    if (cluster.length >= 6) return true;
    if (n == 0 && !last) {
      if (!_legalOnset(cluster)) return true;
    } else if (last) {
      if (!_legalCoda(cluster)) return true;
    } else {
      bool ok = false;
      for (int i = 0; i <= cluster.length && !ok; i++) {
        ok = _legalCoda(cluster.substring(0, i)) &&
            _legalOnset(cluster.substring(i));
      }
      // B10.1 between 簇同一生成管线 (judgment dgm =
      // dg+m 派生尾分割类), 与 -li 基代数同口径。
      if (!ok) {
        final String prevNuc =
            w.substring(nuclei[n - 1].first, nuclei[n - 1].last + 1);
        final String nextNuc = w.substring(nuclei[n].first, nuclei[n].last + 1);
        ok = _betweenClusterOk(cluster, prevNuc, nextNuc);
      }
      if (!ok) return true;
    }
    if (!last) prev = nuclei[n].last + 1;
  }
  // 词尾 -i 借词形: 带辅音簇/双元音才是不透明形 (hoolsi),
  // safari/taxi/bikini 类规则词形放行。
  if (endsI && w.endsWith('i') && w.length >= 5) {
    final String before = w.substring(0, w.length - 1);
    if (RegExp(r'[^aeiou]{2}$').hasMatch(before) ||
        RegExp(r'[aeiou]{2}').hasMatch(w)) {
      return true;
    }
  }
  const Set<String> rareBigrams = <String>{
    'jt',
    'kd',
    'xq',
    'zv',
    'km',
    'jn',
    'qw',
    'zx',
    'vj',
    'jq',
    'qz',
    'xj',
    'fv',
    'sj',
    'zj',
    'cj',
    'gj',
    'fj',
    'hj',
    'kj',
    'lj',
    'mj',
    'pj',
    'rj',
    'tj',
    'wj',
    'yj',
    'bx',
    'cx',
    'dx',
    'fx',
    'gx',
    'hx',
    'jx',
    'kx',
    'mx',
    'nx',
    'px',
    'rx',
    'sx',
    'tx',
    'vx',
    'wx',
    'yx',
  };
  int bad = 0;
  for (int i = 0; i + 1 < w.length; i++) {
    if (rareBigrams.contains(w.substring(i, i + 2))) bad++;
  }
  return bad >= 2;
}

/// 纯字母/字母分隔值是否不透明: 先拆 CamelCase 与分隔段,
/// 任一段不透明即整体不透明; 描述复合词逐段合规放行。
bool _opaqueAlphaValue(String value0) {
  final String value = value0.replaceAll(
      RegExp(r'''^[.,;:!?"'()\[\]{}<>]+|[.,;:!?"'()\[\]{}<>]+$'''), '');
  if (value.isEmpty || RegExp(r'\d').hasMatch(value)) return false;
  final List<String> parts = value
      .replaceAllMapped(RegExp(r'(?<=[a-z0-9])(?=[A-Z])'), (Match m) => ' ')
      .replaceAllMapped(RegExp(r'(?<=[A-Z])(?=[A-Z][a-z])'), (Match m) => ' ')
      .split(RegExp(r'[^A-Za-z]+'))
      .where((String s) => s.isNotEmpty)
      .toList();
  if (parts.isEmpty) return false;
  // 周期重复形 (ababab) 不是描述词。
  final String joined = parts.join().toLowerCase();
  for (int period = 1; period <= 3; period++) {
    if (joined.length >= period * 3 &&
        joined.length % period == 0 &&
        joined == joined.substring(0, period) * (joined.length ~/ period)) {
      return true;
    }
  }
  return parts.any((String p) =>
      _opaqueWordPart(p) ||
      _suffixCoreOpaque(p) ||
      (p.toLowerCase().endsWith('i') && _iCoreOpaque(p.toLowerCase())));
}

/// B9 后缀感知核判定 (单一规范化管线): 绑定路径先剥描述
/// 后缀链 (ness/less/ly/ful/ed/er/est/ing + 复数 es/ies/
/// lies 链, 可链) 再判核不透明, 与粘连路径共用同一管线。
/// 单遍剥离 (B9.3): 元音位置一次扫描建前缀表, 候选核
/// 守卫只看尾簇合法性, 不每轮重扫元音核/全词形; 纯函数
/// 结果有界缓存, 重复行不重算。
/// 剥离守卫 (B8.1 假核): 候选核须带元音核, 且尾簇合法或
/// 以 i/y 结尾才剥; shred/hundred/kindred/sacred/hatred/
/// northwest/southwest/midwest 剥 ed/est 后核 shr/hundr/
/// northw 无元音核或尾簇非法, 不剥, 普通词不被制造成
/// 不透明核。复数链: hoolsinesses/hoolsilesses/
/// hoolsilies/hoolsies/flurbinesses/torabinesses 剥 es/
/// lies/ies 后回同一 i 核判定; novel 复数链
/// vornilesses/miskilies/drelies/sarnilesses/threlilies
/// 同管线回同一核判定 (B9.1)。
final Map<String, bool> _suffixCoreCache = <String, bool>{};
bool _suffixCoreOpaque(String part0) {
  final String key = part0.toLowerCase();
  final bool? cached = _suffixCoreCache[key];
  if (cached != null) return cached;
  final bool result = _suffixCoreOpaqueUncached(key);
  if (_suffixCoreCache.length >= 4096) _suffixCoreCache.clear();
  _suffixCoreCache[key] = result;
  return result;
}

bool _suffixCoreOpaqueUncached(String part0) {
  const List<String> suffixes = <String>[
    'ilinesses',
    'ilesses',
    'nesses',
    'lesses',
    'ness',
    'less',
    'lies',
    'ies',
    'ful',
    'ing',
    'est',
    'ed',
    'er',
    'ly',
    'es',
  ];
  String core = part0;
  // 元音前缀表一次扫描: vowelPrefix[i] = core[0..i) 元音数。
  // 剥离只缩短尾部, 前缀表对所有候选核有效。
  final List<int> vowelPrefix = List<int>.filled(core.length + 1, 0);
  for (int i = 0; i < core.length; i++) {
    vowelPrefix[i + 1] = vowelPrefix[i] + ('aeiouy'.contains(core[i]) ? 1 : 0);
  }
  // 后缀链多义解析 (复数链 vornilesses/miskilies/drelies/
  // hoolsilies 类): 任一合法剥离解析的核不透明即降级,
  // 描述词的任一解析核均描述才照显。
  final Set<String> seen = <String>{core};
  final List<String> queue = <String>[core];
  final List<String> cores = <String>[];
  int queueHead = 0;
  while (queueHead < queue.length) {
    final String current = queue[queueHead++];
    for (final String suffix in suffixes) {
      if (!current.endsWith(suffix)) continue;
      final String candidate = suffix == 'ies'
          ? '${current.substring(0, current.length - 3)}i'
          : (suffix == 'ilesses' || suffix == 'ilinesses')
              ? '${current.substring(0, current.length - suffix.length)}ili'
              : current.substring(0, current.length - suffix.length);
      if (candidate.length < 3) continue;
      final int candLen = suffix == 'ies'
          ? candidate.length - 1
          : (suffix == 'ilesses' || suffix == 'ilinesses')
              ? candidate.length - 3
              : candidate.length;
      if (vowelPrefix[candLen] == 0 && !candidate.endsWith('i')) continue;
      if (!candidate.endsWith('i') &&
          !candidate.endsWith('y') &&
          !_finalClusterLegal(candidate)) {
        continue;
      }
      if (seen.add(candidate)) {
        cores.add(candidate);
        queue.add(candidate);
      }
    }
  }
  // 后缀多义解析: 任一核是真词条身份 (atelierly->atelier,
  // nepalily->nepali) 即描述派生, 不被假核解析 (ateli)
  // 制造成不透明。
  final Set<String> lemmas = quotaAttestedLemmas();
  if (cores.any((String c) =>
      c.length >= 6 && 'aeiou'.contains(c[0]) && lemmas.contains(c))) {
    return false;
  }
  for (final String strippedCore in cores) {
    if (strippedCore.length < 3) continue;
    if (_opaqueWordPart(strippedCore, endsI: false)) return true;
    final String iCore = strippedCore.endsWith('y')
        ? '${strippedCore.substring(0, strippedCore.length - 1)}i'
        : strippedCore;
    if (_iCoreOpaque(iCore)) return true;
  }
  return false;
}

/// 候选核尾簇 (末元音后辅音串) 是否合法 coda 生成形。
bool _finalClusterLegal(String w) {
  int i = w.length;
  while (i > 0 && !'aeiou'.contains(w[i - 1])) {
    i--;
  }
  final String cluster = w.substring(i);
  if (cluster.length <= 1) return true;
  return _legalCoda(cluster) && !_illegalCoda(cluster);
}

/// 元音字形 (nucleus grapheme) 扫描: 长字形优先, qu/gu 的
/// u 作 onset glide 不计核, r 色元音 ar/er/ir/or/ur 只在
/// r 后非元音时成核。返回 (start, end, grapheme) 列表。
List<(int, int, String)> _nucleiOf(String stem) {
  const List<String> graphemes = <String>[
    'eau',
    'eigh',
    'aigh',
    'ough',
    'augh',
    'ai',
    'ay',
    'ea',
    'ee',
    'ei',
    'ey',
    'ie',
    'oa',
    'oi',
    'oy',
    'oo',
    'ou',
    'ow',
    'au',
    'aw',
    'ew',
    'ue',
    'ui',
    'ar',
    'er',
    'ir',
    'or',
    'ur',
    'a',
    'e',
    'i',
    'o',
    'u',
  ];
  const String vowels = 'aeiou';
  final List<(int, int, String)> out = <(int, int, String)>[];
  int i = 0;
  while (i < stem.length) {
    // qu/gu glide: u 后跟元音时不计核 (quirk/quality/guilt)。
    if ((stem[i] == 'q' || stem[i] == 'g') &&
        i + 2 < stem.length &&
        stem[i + 1] == 'u' &&
        vowels.contains(stem[i + 2]) &&
        !(stem[i + 2] == 'i' &&
            i + 3 < stem.length &&
            !vowels.contains(stem[i + 3]) &&
            stem[i + 3] != 'r')) {
      // qui/gui + 辅音: ui 是元音核 (quilt/guild/quilbi 类
      // 同判), u 不作 glide 跳过。
      i += 2;
      continue;
    }
    String? hit;
    for (final String g in graphemes) {
      if (!stem.startsWith(g, i)) continue;
      // r 色元音: r 后须非元音 (storm/carry 分别 or/a+rr)。
      if (g.length == 2 &&
          g[1] == 'r' &&
          i + 2 < stem.length &&
          vowels.contains(stem[i + 2])) {
        continue;
      }
      hit = g;
      break;
    }
    if (hit != null) {
      out.add((i, i + hit.length, hit));
      i += hit.length;
    } else if (stem[i] == 'y' &&
        i > 0 &&
        !vowels.contains(stem[i - 1]) &&
        (i + 1 >= stem.length || !vowels.contains(stem[i + 1]))) {
      // y 作元音核: sympathy/mystery/symmetry/gypsy 类。
      out.add((i, i + 1, 'y'));
      i += 1;
    } else {
      i += 1;
    }
  }
  return out;
}

bool _isRColored(String nucleus) =>
    const <String>{'ar', 'er', 'ir', 'or', 'ur'}.contains(nucleus);

bool _isLongNucleus(String nucleus) =>
    nucleus.length >= 2 && !_isRColored(nucleus);

const Set<String> _digraphOnsets = <String>{
  'ch',
  'sh',
  'th',
  'ph',
  'gh',
  'wh',
  'qu',
  'gu',
  'kh',
  'rh',
};

/// 阻塞音+响音 onset 簇 (bl/cl/fl/gl/pl/br/cr/dr/fr/gr/pr/
/// tr/tw/kw/dw/thr/shr/chr/phr): 与 s 簇 onset (st/sp/sc/
/// sk/sl/sm/sn/sw/squ/sch/scr/spl/spr/str) 分开, 两类
/// onset 后可生成的 coda 重量不同 (B9.1)。
bool _obstruentLiquidOnset(String onset) {
  final List<String> toks = _graphemes(onset);
  if (toks.length < 2) return false;
  if (toks.first == 's') return false;
  const Set<String> liquids = <String>{'l', 'r', 'w', 'y'};
  return liquids.contains(toks.last) && _isObstruent(toks.first);
}

bool _sClusterOnset(String onset) {
  final List<String> toks = _graphemes(onset);
  return toks.length >= 2 && toks.first == 's';
}

/// 阻塞音+liquid 派生 coda 类 (B11.1 -ble/-tle/-fle/-gle/
/// -kle/-ple/-cle/-sle/-dle 静音 e 基尾音节, noble/
/// possible/little/gentle 类): 按 coda 类生成, 不逐词列。
bool _obstruentLiquidCoda(String coda) {
  final List<String> toks = _graphemes(coda);
  if (toks.length == 2) {
    return _isObstruent(toks.first) && toks.last == 'l';
  }
  // 双写/阻塞音簇+liquid 音节尾 (little/middle/brittle/
  // subtle/settle/saddle 类 ttl/ddl/btl)。
  return toks.length == 3 &&
      toks.last == 'l' &&
      toks.take(2).every(_isObstruent);
}

/// coda 非法序列 (响度/同部位代数): 鼻音+阻塞音须同部位
/// (mp/nt/nd/nk/nch/nth/ns 合法, nb/nf/nm/nn/np/nsh/nv/
/// nz 非法); 响音+响音 lr/rl 非法 (ll/rr 双写合法);
/// 阻塞音+响音尾 (除派生 bl/fl/br/pl/tr/str/mbl 与
/// dg/thm 类) 非法; stop+stop 只生成 pt/kt/ct/bt/tz/dg;
/// fric+fric 只生成 th 附属与 months 类 ths。
bool _illegalCoda(String coda) {
  if (coda.length <= 1) return false;
  final List<String> toks = _graphemes(coda);
  if (toks.length <= 1) return false;
  // 派生尾簇 (assembly/multiply/poetry/knowledge 类) 与
  // 附属链 (length/twelfth/tempt/glimpse 类) 由重量规则管。
  const Set<String> derivational = <String>{
    'bl',
    'fl',
    'br',
    'pl',
    'tr',
    'str',
    'mbl',
    'dg',
    'thm',
    'ngth',
    'lfth',
    'mpt',
    'mps',
    'lpt',
    'ndl',
    'ngr',
    'ntr',
    'ppl',
    'mpl',
    'stl',
    'ntl',
    'dl',
    'rdl',
    'ldl',
    'ngl',
    'rthl',
    'nl',
  };
  if (derivational.contains(coda) || _obstruentLiquidCoda(coda)) {
    return false;
  }
  for (int i = 0; i + 1 < toks.length; i++) {
    final String a = toks[i];
    final String b = toks[i + 1];
    if (a == b) continue; // 双写辅音
    final bool aNasal = a == 'm' || a == 'n' || a == 'ng';
    final bool bNasal = b == 'm' || b == 'n' || b == 'ng';
    if (aNasal && _isObstruent(b)) {
      // 同部位: m+p/b/ph, n+t/d/th/s/z/ch/sh/c/k/g/j, ng+k/g/th。
      final bool homorganic =
          (a == 'm' && const <String>{'p', 'b', 'ph', 's', 'f'}.contains(b)) ||
              (a == 'n' &&
                  const <String>{
                    't',
                    'd',
                    'th',
                    's',
                    'z',
                    'ch',
                    'c',
                    'k',
                    'g',
                    'j',
                    'dg',
                  }.contains(b)) ||
              (a == 'ng' && const <String>{'k', 'g', 'th'}.contains(b));
      if (!homorganic) return true;
    }
    if (aNasal && bNasal) return true;
    if ((a == 'l' || a == 'r') && (b == 'l' || b == 'r')) return true;
    if (_isObstruent(a) && _sonorantRank(b) > 0) {
      // 阻塞音+响音只在派生尾 (bl/pl/tr 类, 上面已放行)
      // 与 lv 类 (valve/solve/twelve) 生成。
      if (!(a == 'l' && b == 'v')) return true;
    }
    if (_isStop(a) && _isStop(b)) {
      if (!(b == 't' && const <String>{'p', 'k', 'c', 'b'}.contains(a)) &&
          !(a == 'd' && b == 'g') &&
          !(b == 'z')) {
        return true;
      }
    }
    if (_isFricative(a) && _isFricative(b)) {
      if (!(b == 'th' || (a == 'th' && b == 's') || (a == 'x' && b == 'th'))) {
        return true;
      }
    }
    if (a == 'x' && b != 't' && b != 'th') return true;
  }
  return false;
}

/// B9 i 核判定改生成式音节代数 (删 (onset,nucleus,coda)
/// 三元组枚举表): 核 = 词干 + i。描述形按音节重量与响度
/// 生成: onset 合法性、元音核类 (短/长/r 色/y 核)、coda
/// 响度合法性与重量预算、复杂 onset 与响音 coda 的组合
/// 限制、多音节尾音节的派生后缀生成形。直绑 -i 形与后缀
/// 形共用同一管线同一核判定 (drelchi 直绑拦下,
/// drelchiness 后缀同核拦下; cheesi 生成形放行,
/// cheesiness 照显; costli -li 派生生成, costliness 照显;
/// sli/spri y 核词干生成, slyer/spryness 照显)。
final Map<String, bool> _iCoreCache = <String, bool>{};
bool _iCoreOpaque(String core) {
  final bool? cached = _iCoreCache[core];
  if (cached != null) return cached;
  final bool result = _iCoreOpaqueUncached(core);
  if (_iCoreCache.length >= 4096) _iCoreCache.clear();
  _iCoreCache[core] = result;
  return result;
}

/// C 契约 attestation 证据 (wuse 定版 7870089747): OEWN lemma
/// 只产出 attested 布尔进分析记录, 判定只消费布尔 + 类保持
/// 后缀闭包; 未 attested 决定性形保守, attested 合法形胜
/// (合法误拦优先于 unknown 保守)。词干规范化候选六路
/// 统一同构判定: 茎本身、strip (stem[:-1], il 尾仅
/// len>=5)、stem+y、stem+i admissible; ilbase
/// (stem[:-2]) 与 i2y 仅非决定性形 admissible
/// (B16.1 决定性形同闸), 禁手工加词。
/// B13.2 C5 分类改按词条身份 + 派生形态特征类, 不再尾类
/// 枚举表: 候选须是真词条 (基词本身或规则派生基), 且派生
/// 形态属特征类之一: 静音 e 尾 (辅音+e, bake/grace/tone/
/// abode 类全尾辅音同口径, 不逐尾列)、liquid l 尾音节
/// (model/label/final 类)、th/rt 附属簇尾 (strength/heart
/// 类)、y 尾 (verify/strategy 类)、元音尾 (igloo 类)、
/// i 核+p 尾 (tulip 类)。名词茎 brill/teras 候选尾形不在
/// 特征类内 (ll/s 尾), -liness 派生不豁免保持降级。
bool _attestedStem(String stem, {bool stripL = true}) {
  if (stem.length < 4) return false;
  final Set<String> lemmas = quotaAttestedLemmas();
  final List<String> candidates = <String>[stem];
  // -y 规则派生候选: 原 f/c/g/s 尾与长茎, 加元音首
  // -y 名词茎 (anomy/apathy/enemy/ninety 类 m/n/v/t 尾);
  // l/r 尾茎不加 (famil/velar 类 -liness 保持降级)。
  if (stem.endsWith('f') ||
      stem.endsWith('c') ||
      stem.endsWith('g') ||
      stem.endsWith('s') ||
      stem.length >= 6 ||
      const <String>{'m', 'n', 'v', 't'}.contains(stem[stem.length - 1]) ||
      ('aeiou'.contains(stem[0]) &&
          !stem.endsWith('ll') &&
          stem.endsWith('l'))) {
    candidates.add('${stem}y');
  }
  if (stripL && stem.endsWith('l') && !stem.endsWith('ll')) {
    // B15.1 候选与尾单元同构: il 尾茎 stem[:-1] 把 il
    // 拆成 i+l, base+i 候选仅 len>=5 i 尾真基 admissible
    // (sushi/okapi/alibi 类), len4 base+i (buyi/taxi/kami
    // 类) 不洗白决定性 il 茎; bodil/heartil 靠 stem+y,
    // pupil/nihil 靠茎本身词条, 不受此闸。
    final String stripCandidate = stem.substring(0, stem.length - 1);
    if (!stem.endsWith('il') || stripCandidate.length >= 5) {
      candidates.add(stripCandidate);
    }
    candidates.add('${stem}y');
    candidates.add('${stem}i');
  }
  // B16.1 六路候选统一同构: 茎本身/strip/stem+y/stem+i
  // admissible; ilbase (stem[:-2]) 与 i2y (base i->y)
  // 仅非决定性形 admissible — 决定性 il 茎把 il 拆作
  // 后缀拿基词条给 nonce 茎背书 (bathil/bragil 类),
  // 与 B15.1 strip 洗白同类, 决定性形内无合法独占案例
  // (heartil/bodil 靠 stem+y, pupil/nihil 靠茎本身,
  // sushil/okapil/alibil 靠 len>=5 strip); 非决定性
  // th 簇真基 (earthil/strengthil/warmthil 类 between
  // >=2 grapheme) 靠 ilbase 合法胜, 不误拦。
  if (stem.endsWith('il') &&
      !_decisiveRootTailShape(stem, _nucleiOf(stem))) {
    final String base = stem.substring(0, stem.length - 2);
    candidates.add(base);
    if (base.endsWith('i')) {
      candidates.add('${base.substring(0, base.length - 1)}y');
    }
  }
  bool featureClass(String c) {
    // B14.2 attestation 候选统一 len>=4: il 基/stripL
    // len3 词条 (bel/aba 类) 不洗白决定性 nonce 茎。
    if (c.length < 4) return false;
    final String last = c[c.length - 1];
    final String prev = c[c.length - 2];
    // 静音 e 尾: 辅音 + e (bake/grace/place/tone/abode)。
    if (last == 'e' && !'aeiou'.contains(prev)) return true;
    // liquid l 尾音节 (model/label/final/angel), 双 ll 除外
    // (brill 类名词茎不豁免)。
    if (last == 'l' && prev != 'l') return true;
    // th/rt 附属簇尾 (strength/warmth/heart)。
    if (c.endsWith('th') || c.endsWith('rt')) return true;
    // y 尾派生基 (verify/strategy/homely)。
    if (last == 'y') return true;
    // 元音尾真基 (igloo/epa 类; abal/anel 类 nonce 茎由
    // 根+尾身份核 stripL:false 挡, 不靠长度)。
    if ('aiou'.contains(last)) return true;
    if (last == 'i' && c.length >= 5) return true;
    // g/p 尾词条身份真基 (tulip/debug/setup/bebop 与
    // gaap/nadp/vamp len4 p 尾类, B14.3 下限统一
    // len>=4; 候选本身真词条, nonce p 茎不在词表)。
    if (last == 'g' || last == 'p') return true;
    // 鼻音/r 尾真基 (atom/oven/item/velar 类); s 尾名词茎
    // (teras 类) 与 ll 尾 (brill 类) 不在此列。
    if ('aeiou'.contains(c[0]) && (last == 'm' || last == 'n' || last == 'r')) {
      return true;
    }
    // ng 附属尾真基 (aching/along/using 类 -ing/-ong 派生)。
    if ('aeiou'.contains(c[0]) && c.endsWith('ng')) return true;
    return false;
  }

  // 元音首词条身份: 茎本身是真词条即真基合法胜
  // (eyas/ayah/ubykh/atelier 类尾形不限)。
  if ('aeiou'.contains(stem[0]) &&
      !stem.endsWith('ll') &&
      lemmas.contains(stem)) {
    return true;
  }
  return candidates.any((String c) => featureClass(c) && lemmas.contains(c));
}

/// 决定性根+尾形 (P2 disjoint 边界): 双短核非 r 色、
/// between 单 grapheme、尾 coda 单 grapheme 阻塞音/l/r
/// (静音 e 剥离)。B13.1 元音首茎同属决定性形 (删 onset
/// 非空条件, 不按 onset 枚举): abod/egob 类未 attested
/// 保守, abode/igloo 类 attested 真基合法胜。与合法族
/// 特征级 disjoint:
/// r 色尾核 (L3)、响音簇 between>=2 (L4)、三核、长核
/// 均不在此形; 重叠处 attested 真基合法 pass 胜。
bool _decisiveRootTailShape(String stem, List<(int, int, String)> nuclei) {
  if (nuclei.length != 2) return false;
  final (int, int, String) first = nuclei.first;
  final (int, int, String) last = nuclei.last;
  final bool vowelInitial = first.$1 == 0;
  // 元音首 glide 首核 (awab/ayab 类 w/y between 合并核)
  // 同属决定性形; 辅音首长核仍不在此形。
  final bool glideFirst = vowelInitial &&
      const <String>{'aw', 'ay', 'ew', 'ey', 'ow', 'oy'}.contains(first.$3);
  if (!glideFirst && (first.$3.length != 1 || _isRColored(first.$3))) {
    return false;
  }
  // 元音首尾核 r 色 (abor/odor 类 fc=r) 同属决定性形,
  // r 并入尾核故 coda 为空; attested 真基合法胜。
  final bool rColoredLast = vowelInitial && _isRColored(last.$3);
  if (!rColoredLast && (last.$3.length != 1 || _isRColored(last.$3))) {
    return false;
  }
  final String between = stem.substring(first.$2, last.$1);
  // B14.1 glide 首核 between 0 或 1 grapheme 同属决定性
  // 形 (awab 与 awbab/awthab 类; w/y 已入核, between
  // 为其后辅音 grapheme 含 th/ch/sh)。between>=2
  // 簇生成边界不变 (已知限制)。
  final int betweenLen = _graphemes(between).length;
  if (glideFirst ? betweenLen > 1 : betweenLen != 1) return false;
  String finalCoda = stem.substring(last.$2);
  if (finalCoda.length >= 2 &&
      finalCoda.endsWith('e') &&
      !'aeiou'.contains(finalCoda[finalCoda.length - 2])) {
    finalCoda = finalCoda.substring(0, finalCoda.length - 1);
  }
  final List<String> codaToks = _graphemes(finalCoda);
  if (codaToks.length != (rColoredLast ? 0 : 1)) return false;
  // 元音首决定性形尾 coda 全单 grapheme 类 (含 r/m/n
  // 描述尾, 父头同降级; attested 真基 atom/oven/idol
  // 合法胜)。辅音首 fc=r/m/n 仍描述歧义已知限制。
  if (vowelInitial) return true;
  return _isObstruent(codaToks.single) ||
      codaToks.single == 'l' ||
      codaToks.single == 'r';
}

bool _iCoreOpaqueUncached(String core) {
  if (!core.endsWith('i')) return false;
  final String stem = core.substring(0, core.length - 1);
  // 短词干 (dai/babi/ladi/copi/citi 类 baby/lady/copy/city
  // 派生形, ly 剥离后 dai) 是描述形; 直绑短 -i 形同口径
  // 照显, 不作强形逃逸。
  if (stem.length < 3) return false;
  final List<(int, int, String)> nuclei = _nucleiOf(stem);
  if (nuclei.isEmpty) {
    // y 核词干 (sly/spry/fly/try/cry/dry/spy/sky/scry 类):
    // 词干本身是合法 onset 簇才生成, jtd/zxv/krl 类不生成。
    return !_legalOnset(stem);
  }
  // 静音 e 不计核: price/spice/hope/care/cheese/bounce 类
  // 词干尾辅音+e, 且另有元音核时尾 e 是静音形。
  if (nuclei.length >= 2 &&
      stem.endsWith('e') &&
      nuclei.last.$3 == 'e' &&
      nuclei.last.$2 == stem.length) {
    nuclei.removeLast();
  }
  // C 契约闸门: attested 真基合法胜 (B12.1); 决定性
  // 根+尾形未 attested 保守不透明 (B12.2 fc=l/g/p 网格
  // 与直绑不变式同口径, 后缀形不得洗白 nonce 茎)。
  if (_attestedStem(stem)) return false;
  if (_decisiveRootTailShape(stem, nuclei)) return true;
  // B10.1 -li 派生解析 (brotherliness/motherliness/
  // ugliness/heavenliness/scholarliness/womanliness 类):
  // stem 尾 l 是 -ly 派生后缀, 基词干走完整词干代数
  // (mono+poly 同一管线递归, 不设单核门); 基须辅音尾
  // 或静音 e 尾, 元音尾根+li (vorni/miski/sarni 类)
  // 不解析, 仍走原判定降级。
  // B13.1 -ili 入口同闸门: stem 尾 il 的基 (egobil->egob)
  // 是决定性根+尾 nonce 则整核不透明, 不经 poly -ili
  // 描述分支绕过; family/emily/heartily 基非决定性形。
  if (stem.endsWith('il')) {
    final String ilBase = stem.substring(0, stem.length - 2);
    if (_rootTailNonce(ilBase, _nucleiOf(ilBase))) return true;
  }
  if (stem.endsWith('l') && _liDerivativeDescriptive(stem)) {
    return false;
  }
  // B11.2 根+尾单一管线: stem 尾 l 的 poly fc=l/ll 入口
  // (totipl/tofull 类) 与 -li 基入口共用同一根+尾判定,
  // 基 (stem 去尾 l) 是根+尾 nonce 则整核不透明, 不经
  // -ili/ll 分支绕过; family/civil/homily/comely/italy
  // 类尾音节生成基不在此列。
  if (nuclei.length >= 2 && stem.endsWith('l')) {
    final String base = stem.substring(0, stem.length - 1);
    final List<(int, int, String)> baseNuclei = _nucleiOf(base);
    if (baseNuclei.length >= 2 &&
        base.endsWith('e') &&
        baseNuclei.last.$3 == 'e' &&
        baseNuclei.last.$2 == base.length) {
      baseNuclei.removeLast();
    }
    if (_rootTailNonce(base, baseNuclei)) return true;
  }
  if (nuclei.length == 1) {
    return !_monoStemDescriptive(stem, nuclei.single);
  }
  return !_polyStemDescriptive(stem, nuclei);
}

bool _onsetOk(String onset) =>
    onset.isEmpty ||
    onset.length == 1 ||
    _digraphOnsets.contains(onset) ||
    _legalOnset(onset);

/// -li 派生基生成 (B10.1): base = stem 去尾 l, base 须
/// 辅音尾或静音 e 尾 (love/safe/shape/cheese 类), 元音
/// 尾 (vorni/miski/sarni/threli 类根+li) 不解析; base
/// 按完整词干代数 _stemDescriptive 判定, 基不生成则
/// -li 形降级 (drelli 基 drel、snarpli 基 snarp 类)。
bool _liDerivativeDescriptive(String stem) {
  if (stem.length < 3) return false;
  final String base = stem.substring(0, stem.length - 1);
  final String last = base[base.length - 1];
  if ('aiou'.contains(last)) return false;
  if (last == 'e' &&
      (base.length < 3 ||
          'aeiou'.contains(base[base.length - 2]) ||
          // 静音 e 基须另有元音核 (love/safe/shape/
          // cheese 类); dre/be 类单核 e 尾不解析
          // (drelies 复数链同核降级)。
          _nucleiOf(base).length < 2)) {
    return false;
  }
  return _stemDescriptive(base);
}

/// 根+尾 nonce 单一判定 (B11.2): 双核、首核短单非 r 色、
/// between 单 grapheme、尾核短单非 r 色、尾 coda 单
/// grapheme 阻塞音或 l/r, 且尾音节类不生成 (zorab/
/// torap/toral/torip/toful/tomag/toture 类)。-li 基
/// 代数与 poly fc=l/ll 入口共用此判定, 不再一处拦
/// 一处放。woman/heaven/garden 类尾鼻音、brother/
/// scholar 类 r 色尾核、captain 类长尾核、poet/lion
/// 类空 between 不在此列。
bool _rootTailNonce(String stem, List<(int, int, String)> nuclei) {
  // C 契约: 决定性形 + 未 attested = nonce; attested 真基
  // (model/legal/dosage 类) 合法胜。尾音节类生成表已删
  // (C4/C7 去配对枚举), 不再按 onset/核/between 配对放行。
  return _decisiveRootTailShape(stem, nuclei) &&
      !_attestedStem(stem, stripL: false);
}

/// 完整词干代数 (B10.1 -li 基): 单核走 mono 基代数
/// (coda 重量生成, ug/warmth/depth 类), 多核走音节
/// 代数 (首 onset 合法、between 簇 coda+onset 分割
/// 生成、尾 coda 重量生成; brother/heaven/scholar/
/// soldier/coward/woman/captain/gentleman 类 r 色尾
/// 音节、响音簇 between、阻塞音+响音 coda 基均生成)。
bool _stemDescriptive(String stem) {
  if (stem.length < 2) return false;
  if (_attestedStem(stem, stripL: false)) return true;
  final List<(int, int, String)> nuclei = _nucleiOf(stem);
  if (nuclei.isEmpty) return _legalOnset(stem);
  if (nuclei.length >= 2 &&
      stem.endsWith('e') &&
      nuclei.last.$3 == 'e' &&
      nuclei.last.$2 == stem.length) {
    nuclei.removeLast();
  }
  if (nuclei.length == 1) {
    return _monoBaseDescriptive(stem, nuclei.single);
  }
  final String onset = stem.substring(0, nuclei.first.$1);
  if (!_onsetOk(onset)) return false;
  for (int i = 0; i + 1 < nuclei.length; i++) {
    final String between = stem.substring(nuclei[i].$2, nuclei[i + 1].$1);
    if (!_betweenClusterOk(between, nuclei[i].$3, nuclei[i + 1].$3)) {
      return false;
    }
  }
  final (int, int, String) last = nuclei.last;
  String finalCoda = stem.substring(last.$2);
  if (finalCoda.length >= 2 &&
      finalCoda.endsWith('e') &&
      !'aeiou'.contains(finalCoda[finalCoda.length - 2])) {
    finalCoda = finalCoda.substring(0, finalCoda.length - 1);
  }
  final List<String> codaToks = _graphemes(finalCoda);
  if (codaToks.length > 2) return false;
  if (finalCoda.isNotEmpty &&
      !_legalCoda(finalCoda) &&
      !_obstruentLiquidCoda(finalCoda) &&
      finalCoda.length != 1) {
    return false;
  }
  if (_illegalCoda(finalCoda) && !_legalCodas.contains(finalCoda)) {
    return false;
  }
  // r 色尾音节重量: 尾簇只生成 st/th 附属 (harvest/
  // forest 类尾 st, brother/scholar 尾空, soldier 尾 r)。
  if (_isRColored(last.$3) && codaToks.length >= 2) {
    return const <String>{'st', 'mth', 'lth', 'rth', 'ngth', 'lfth'}
        .contains(finalCoda);
  }
  // 根+尾形基不生成: 与 poly fc=l 入口共用单一判定
  // _rootTailNonce (尾音节类 -age/-ture/-il/-el/-al/-ar
  // 生成基除外, B11.1)。
  if (_rootTailNonce(stem, nuclei)) return false;
  // 尾短核簇 coda 只生成 nt/st/nd 附属类 (harvest/
  // judgment/husband 类); toremb e+mb、torans a+ns、
  // toratr a+tr、torenc e+nc 类根+尾不生成。
  if (last.$3.length == 1 &&
      !_isRColored(last.$3) &&
      codaToks.length == 2 &&
      !_obstruentLiquidCoda(finalCoda) &&
      !const <String>{'nt', 'st', 'nd'}.contains(finalCoda)) {
    return false;
  }
  // e+e 响音 between + m 尾根形不生成 (velem/torem
  // 类; golem/harem/problem/system/item 类首核非 e
  // 或 between 非响音不在此列)。
  if (nuclei.length == 2 &&
      nuclei.first.$3 == 'e' &&
      last.$3 == 'e' &&
      finalCoda == 'm') {
    final String between = stem.substring(nuclei.first.$2, nuclei.last.$1);
    if (const <String>{'l', 'r'}.contains(between)) return false;
  }
  return true;
}

/// between 簇生成 (B10.1): 单 grapheme/双写、整簇 onset
/// (thr/shr/chr/scr/str/spl/spr/bl/br 类, mithril/
/// nobleman 类)、整簇 coda (ng/st 类, stranger/
/// eastern 类)、coda+onset 分割 (ld/rd/nt/pt/st/rt/
/// lth 类, soldier/garden/captain/heartily 类) 均按
/// onset/coda 类生成, 不查词表; 空 between 只在长核/
/// r 色核相邻时生成 (coward ow+ar、poet/lion 类)。
bool _betweenClusterOk(String between, String prevNuc, String nextNuc) {
  if (between.isEmpty) {
    // 元音相邻 (hiatus): 长核/r 色核相邻 (coward ow+ar)
    // 与 i/o 起首相邻 (poet o+e、lion/senior i+o 类)
    // 生成; a+o 类短核相邻 (kaon 类) 不生成。
    return _isLongNucleus(prevNuc) ||
        _isRColored(prevNuc) ||
        _isLongNucleus(nextNuc) ||
        _isRColored(nextNuc) ||
        prevNuc == 'y' ||
        nextNuc == 'y' ||
        (const <String>{'i', 'o'}.contains(prevNuc) &&
            const <String>{'a', 'e', 'o'}.contains(nextNuc)) ||
        (prevNuc == 'u' && const <String>{'a', 'e'}.contains(nextNuc));
  }
  final List<String> toks = _graphemes(between);
  if (toks.length == 1) return true;
  if (toks.length == 2 && toks[0] == toks[1]) return true;
  if (toks.length > 4) return false;
  if (toks.length <= 3 && _legalOnset(between)) return true;
  if (toks.length <= 2 && _legalCoda(between) && !_illegalCoda(between)) {
    return true;
  }
  for (int i = 1; i < toks.length; i++) {
    final String left = toks.sublist(0, i).join();
    final String right = toks.sublist(i).join();
    if (i > 2) continue;
    // 派生尾簇作左 coda (judgment dgm = dg+m 类)。
    final bool leftOk =
        (_legalCoda(left) || _obstruentLiquidCoda(left) || left.length == 1) &&
                (!_illegalCoda(left) || _legalCodas.contains(left)) ||
            const <String>{
              'dg',
              'thm',
              'mbl',
              'ndl',
              'ngr',
              'ntr',
              'ppl',
              'mpl',
              'stl',
              'ntl',
              'dl',
              'nl',
              'rdl',
              'ldl',
              'ngl',
              'rthl',
            }.contains(left);
    if (leftOk && _onsetOk(right)) {
      return true;
    }
  }
  return false;
}

/// mono 基代数 (B10.1): onset 合法、coda 按重量生成
/// (ug 单 coda、warmth/depth/breadth th 附属簇、
/// saint/paint 鼻音簇、health/field 响音簇、grand/
/// blind/blond 复杂 onset+鼻音簇类); 复杂 onset+短核
/// +单 l coda (drel/threl/kwil/bral 类) 与 r 色核簇
/// coda 非 st/th 附属 (gorp/norp/gorpth 类) 不生成。
bool _monoBaseDescriptive(String stem, (int, int, String) nucleus) {
  final String onset = stem.substring(0, nucleus.$1);
  final String nuc = nucleus.$3;
  String coda = stem.substring(nucleus.$2);
  if (coda.length >= 2 &&
      coda.endsWith('e') &&
      !'aeiou'.contains(coda[coda.length - 2])) {
    coda = coda.substring(0, coda.length - 1);
  }
  if (!_onsetOk(onset)) return false;
  if (_illegalCoda(coda) && !_legalCodas.contains(coda)) return false;
  final List<String> codaToks = _graphemes(coda);
  final bool codaOk = coda.isEmpty ||
      coda.length == 1 ||
      _legalCoda(coda) ||
      _obstruentLiquidCoda(coda) ||
      const <String>{
        'ngr',
        'ndl',
        'mbl',
        'ppl',
        'mpl',
        'pl',
        'ntr',
        'dg',
        'thm',
        'stl',
        'ntl',
        'rthl',
        'ngl',
        'ldl',
        'rdl',
        'll',
        'rr',
        'dl',
        'nl',
      }.contains(coda);
  if (!codaOk) return false;
  if (codaToks.length > 3) return false;
  // 复杂 onset + 短核 + 单 l coda 不生成 (drel/threl/
  // kwil/bral/sclil 类根+尾; full/dull 简单 onset 与
  // droll 双写 ll 不在此列)。
  if (_graphemes(onset).length >= 2 &&
      !_isLongNucleus(nuc) &&
      !_isRColored(nuc) &&
      coda == 'l') {
    return false;
  }
  if (coda.endsWith('l') && stem.length >= 4) {
    if (_obstruentLiquidOnset(onset) &&
        !_isLongNucleus(nuc) &&
        !_isRColored(nuc) &&
        (coda.startsWith('l') || coda.startsWith('r')) &&
        coda != 'll') {
      return false;
    }
    final String base = stem.substring(0, stem.length - 1);
    return _stemDescriptive(base) ||
        const <String>{'rthl', 'ntl', 'ldl', 'rdl', 'stl', 'ngl'}
            .contains(coda);
  }
  if (_isRColored(nuc)) {
    if (codaToks.length >= 2) {
      return (coda == 'st' &&
              (onset.length <= 1 || _digraphOnsets.contains(onset))) ||
          const <String>{'mth', 'lth', 'rth', 'ngth', 'lfth', 'ndth'}
              .contains(coda);
    }
    return _rColoredMonoDescriptive(onset, nuc, coda, codaToks);
  }
  if (_isLongNucleus(nuc)) {
    if (codaToks.length > 2) {
      return const <String>{'ngth', 'lfth', 'ndth'}.contains(coda);
    }
    if (codaToks.length == 2 && _sonorantRank(codaToks.first) > 0) {
      // 鼻音簇长核后整族生成 (saint/paint/joint/count/
      // sound 类); 响音簇只 ea/ie/ui 核后生成 (health/
      // field/build 类, hoolb/quilb 类不生成)。
      if (codaToks.first == 'm' ||
          codaToks.first == 'n' ||
          codaToks.first == 'ng') {
        return true;
      }
      if (nuc == 'ou') {
        return const <String>{'nt', 'nd', 'nc', 'rt', 'rc', 'rs', 'ld'}
            .contains(coda);
      }
      if (nuc == 'ow') return coda == 'wth';
      if (!const <String>{'ea', 'ie', 'ui'}.contains(nuc)) return false;
      if (nuc == 'ui' &&
          !(coda == 'ld' && onset != 'qu' && onset != 'q' || coda == 'lt')) {
        return false;
      }
      // ea 核响音簇按 coda 类生成 (health lth、heart
      // rt、learn/earn rn、heard/beard rd 类)。
      if (nuc == 'ea' &&
          !const <String>{'lth', 'rt', 'rn', 'rd', 'rth'}.contains(coda)) {
        return false;
      }
      if (nuc == 'ie' && !(coda == 'ld' || coda == 'nd')) return false;
    }
    return true;
  }
  if (_obstruentLiquidOnset(onset) &&
      codaToks.length >= 2 &&
      (codaToks.first == 'l' || codaToks.first == 'r')) {
    return false;
  }
  if (onset == 'v' &&
      codaToks.length >= 2 &&
      _sonorantRank(codaToks.first) > 0 &&
      coda != 'lv') {
    return false;
  }
  if (coda == 'x') return true;
  if (codaToks.length >= 3) {
    return const <String>{'ngth', 'lfth', 'mpt', 'mps', 'lpt', 'ndth'}
        .contains(coda);
  }
  return true;
}

bool _monoStemDescriptive(String stem, (int, int, String) nucleus) {
  final String onset = stem.substring(0, nucleus.$1);
  final String nuc = nucleus.$3;
  String coda = stem.substring(nucleus.$2);
  // 静音 e: price/spice/wire/hope/care/cheese/bounce 类
  // coda 尾 e 不计 (ce->c, nce->nc, re->r/空)。
  if (coda.length >= 2 &&
      coda.endsWith('e') &&
      !'aeiou'.contains(coda[coda.length - 2])) {
    coda = coda.substring(0, coda.length - 1);
  }
  if (!_onsetOk(onset)) return false;
  if (_illegalCoda(coda) && !_legalCodas.contains(coda)) return false;
  final List<String> codaToks = _graphemes(coda);
  final bool codaOk = coda.isEmpty ||
      coda.length == 1 ||
      _legalCoda(coda) ||
      _obstruentLiquidCoda(coda) ||
      const <String>{
        'ngr',
        'ndl',
        'mbl',
        'ppl',
        'mpl',
        'pl',
        'ntr',
        'dg',
        'thm',
        'stl',
        'ntl',
        'rthl',
        'ngl',
        'ldl',
        'rdl',
        'll',
        'rr',
        'dl',
        'nl',
      }.contains(coda);
  if (!codaOk) return false;

  // -li 派生生成 (costly/earthly/ghostly/godly/kingly/
  // lordly/manly/saintly/worldly/friendly/humbly/supply/
  // comply/reply/fully/dully/bully/folly/jolly 类): 词干
  // 尾 l 是派生后缀, 基词干按同一代数判定; 复杂阻塞音+
  // 响音 onset + 短元音 + 响音 coda 的 drelli/threlli/
  // kwilli 类根+尾不生成。
  if (coda.endsWith('l') && stem.length >= 4) {
    if (_obstruentLiquidOnset(onset) &&
        !_isLongNucleus(nuc) &&
        !_isRColored(nuc) &&
        (coda.startsWith('l') || coda.startsWith('r'))) {
      return false;
    }
    // 基词干须本身生成 (snarpli 基 snarp 不生成); B10.1
    // 基走完整词干代数 (mono+poly 同一管线, 不设单核
    // 门); earthli/saintli/worldli/lordli 类基尾簇
    // rth/nt/ld/rd 与 -li 叠加的 rthl/ntl/ldl/rdl
    // 派生重量形放行。
    final String base = stem.substring(0, stem.length - 1);
    final bool baseOk = _stemDescriptive(base);
    return baseOk ||
        const <String>{'rthl', 'ntl', 'ldl', 'rdl', 'stl', 'ngl'}
            .contains(coda);
  }
  // -ri 派生生成 (entry/country/angry/hungry 类): 词干尾
  // r 是派生后缀, 基词干尾簇合法才生成; flubbr 类复杂
  // onset + 短元音 + 双写尾不生成。
  if (coda.endsWith('r') && codaToks.length >= 3) {
    if (_obstruentLiquidOnset(onset) && !_isLongNucleus(nuc)) {
      return false;
    }
    return true;
  }

  if (_isRColored(nuc)) {
    // r 色核 th 附属簇与 mono 基同口径 (warmth mth 类,
    // B11.1; gorpth 类 pth 不在此列)。
    if (codaToks.length >= 2) {
      return (coda == 'st' &&
              (onset.length <= 1 || _digraphOnsets.contains(onset))) ||
          const <String>{'mth', 'lth', 'rth', 'ngth', 'lfth', 'ndth'}
              .contains(coda);
    }
    return _rColoredMonoDescriptive(onset, nuc, coda, codaToks);
  }
  if (_isLongNucleus(nuc)) {
    // 长元音核重量预算: coda 至多 2 grapheme; 响音+阻塞音
    // coda 只在 ea/ie/ui 核后生成 (health/field/build/
    // guilt 类), oo/ou/ow/ai/oa/oi/au/ew/ei 核后响音簇
    // 不生成 (hoolbi/quilbi 类根+尾)。
    if (codaToks.length > 2) return false;
    if (codaToks.length == 2 && _sonorantRank(codaToks.first) > 0) {
      if (!const <String>{'ea', 'ie', 'ui', 'ou', 'ow'}.contains(nuc)) {
        return false;
      }
      if (nuc == 'ow') return coda == 'wth';
      // ou 核响音簇按 coda 类生成 (count nt、sound nd、
      // bounce nc、court rt、source rc、course rs、
      // could ld 类, B10.1 courtier 基)。
      if (nuc == 'ou' &&
          !const <String>{'nt', 'nd', 'nc', 'rt', 'rc', 'rs', 'ld'}
              .contains(coda)) {
        return false;
      }
      // ui 核响音簇只生成 ld/lt (build/guild/guilt/quilt/
      // built), qu onset 只生成 lt (quilt), quilbi/quilchi/
      // quildi 类不生成; ea 响音簇按 coda 类生成
      // (health lth、heart rt、learn rn、heard rd,
      // B10.1); ie 只生成 ld/nd (field/shield/friend/
      // fiend)。
      if (nuc == 'ui' &&
          !(coda == 'ld' && onset != 'qu' && onset != 'q' || coda == 'lt')) {
        return false;
      }
      if (nuc == 'ea' &&
          !const <String>{'lth', 'rt', 'rn', 'rd', 'rth'}.contains(coda)) {
        return false;
      }
      if (nuc == 'ie' && !(coda == 'ld' || coda == 'nd')) return false;
    }
    return true;
  }
  // 短元音核 (a/e/i/o/u/y):
  // 复杂阻塞音+响音 onset 后响音起首 coda 簇不生成
  // (drelchi/threlchi/kwilchi/krelpshi 类根+尾; scalpi/
  // sculpti/skulki/squelchi 的 s 簇 onset 与 clampi/
  // plumpy/glimpsy/fringy/branchy/trenchy 的鼻音起首
  // coda 不在此列)。
  if (_obstruentLiquidOnset(onset) &&
      codaToks.length >= 2 &&
      (codaToks.first == 'l' || codaToks.first == 'r')) {
    return false;
  }
  // v onset 后响音簇只生成 lv (valve/solve/twelve 类),
  // velbi/velpi/velchi 类根+尾不生成。
  if (onset == 'v' &&
      codaToks.length >= 2 &&
      _sonorantRank(codaToks.first) > 0 &&
      coda != 'lv') {
    return false;
  }
  if (coda == 'x') return true;
  // coda 重量预算: 3+ grapheme 只生成派生尾 (上 -li/-ri)
  // 与附属链 ngth/lfth/mpt/mps/lpt (length/twelfth/
  // tempt/glimpse/sculpt 类); miskti 类阻塞音三连不生成。
  if (codaToks.length >= 3) {
    return const <String>{'ngth', 'lfth', 'mpt', 'mps', 'lpt'}.contains(coda);
  }
  return true;
}

/// r 色元音单音节生成: r 色核本身占重量, coda 至多 1
/// grapheme (st 附属 worst/first/burst/thirst 除外);
/// sarnbi/gorppi 类根+尾 coda 2+ grapheme 不生成。单
/// coda 按尾音类生成 onset/核组合 (herb/curb/verb/garb/
/// barb/carb/orb/blurb, sharp/carp/harp/tarp/warp/corp/
/// burp/slurp/chirp/twirp, storm/squirm/form/norm/dorm/
/// worm/term/germ/firm/farm/harm/charm/warm, horse/nurse/
/// terse/verse/purse/curse/worse/sparse, spark/stark/
/// snark/park/dark/bark/lark/mark/shark/fork/pork/cork/
/// stork/work/clerk/jerk/perk/kirk/dirk/smirk/burk/lurk/
/// murk/turk, scurv/serve/nerve/curve/swerve, scarce/
/// force, tardi/sturdi/word/lord/cord/ford/sword/ward/
/// hard/card/yard/lard/bard/nerd/herd/bird/third/curd/
/// turd, dwarf/scarf/wharf/turf/surf/serf, hearty/party/
/// dirty/thirty/forty/sport/short/sort/port/fort/wart/
/// heart/part/chart/start/smart/dart/cart/fart/mart/tart/
/// hurt/curt/blurt/flirt/shirt/skirt/squirt/dirt/pert,
/// north/forth/torch/porch/scorch/harsh/marsh/march/arch/
/// starch/perch/church/birch/lurch, snarl/snare/blare/
/// flare/scare/spare/stare/share/care/dare/fare/hare/mare/
/// pare/rare/tare/ware/bare/char/scar/star/far/jar/bar/
/// car/tar/war/blur/slur/spur/fur/cur, sorry/hurry/merry/
/// carry/cherry/berry/worry/furry/blurry/starry, barn/
/// darn/fern/stern/turn/burn/churn/warn/yarn/corn/horn/
/// morn/torn/worn/born 类); zorbi/torbi/flurpi/blorpi/
/// snarbi/tormi/flurmi/blormi/snarmi/torsi/flursi/blorsi/
/// snarsi 类 onset/核/尾音组合不生成。
bool _rColoredMonoDescriptive(
    String onset, String nuc, String coda, List<String> codaToks) {
  if (onset == 'z') return false;
  if (codaToks.length >= 2) {
    return coda == 'st' &&
        (onset.length <= 1 || _digraphOnsets.contains(onset));
  }
  if (coda.isEmpty) return true;
  final bool liquidOnset = _obstruentLiquidOnset(onset);
  final bool sCluster = _sClusterOnset(onset);
  switch (coda) {
    case 'b':
      if (liquidOnset && onset != 'bl') return false;
      if (sCluster) return false;
      return nuc != 'or' || onset.isEmpty;
    case 'p':
      if (liquidOnset && onset != 'sl' && onset != 'tw') return false;
      if (sCluster && onset != 'sl') return false;
      return nuc != 'or' || onset == 'c';
    case 'm':
      if (liquidOnset || onset == 'sn' || onset == 'sm') return false;
      if (nuc == 'or') {
        return const <String>{'f', 'n', 'd', 'w', 'st'}.contains(onset);
      }
      if (nuc == 'er') return const <String>{'t', 'g'}.contains(onset);
      if (nuc == 'ir') return const <String>{'f', 'squ'}.contains(onset);
      if (nuc == 'ar') {
        return const <String>{'f', 'h', 'ch', 'w'}.contains(onset);
      }
      return false;
    case 's':
      if (liquidOnset || onset == 'sn' || onset == 'sm') return false;
      if (nuc == 'or') return const <String>{'h', 'w'}.contains(onset);
      if (nuc == 'ur') return const <String>{'n', 'p', 'c'}.contains(onset);
      if (nuc == 'er') return const <String>{'t', 'v'}.contains(onset);
      if (nuc == 'ar') return const <String>{'sp', 'sc'}.contains(onset);
      return false;
    case 'g':
      // -arge 尾音节类 (large/charge/barge/marge/targe 类,
      // B11.1; zarge/varge 类不生成)。
      if (nuc == 'ar') {
        return const <String>{'l', 'ch', 'b', 'm', 't'}.contains(onset);
      }
      if (nuc == 'or') return const <String>{'f', 'g'}.contains(onset);
      if (nuc == 'ur') return const <String>{'p', 's', ''}.contains(onset);
      if (nuc == 'er') return const <String>{'v', 'm', 's'}.contains(onset);
      return false;
    case 'k':
      if (nuc == 'ar') {
        return const <String>{
          'p',
          'd',
          'b',
          'l',
          'm',
          'sh',
          'st',
          'sn',
          'sc',
          'sp',
        }.contains(onset);
      }
      if (nuc == 'or') {
        return const <String>{'f', 'p', 'c', 'st', 'w'}.contains(onset);
      }
      if (nuc == 'er') return const <String>{'cl', 'j', 'p'}.contains(onset);
      if (nuc == 'ir') {
        return const <String>{'k', 'd', 'sm', 'q', 'qu'}.contains(onset);
      }
      if (nuc == 'ur') {
        return const <String>{'b', 'l', 'm', 't'}.contains(onset);
      }
      return false;
    case 'v':
      if (nuc == 'er') return const <String>{'s', 'n', 'sw'}.contains(onset);
      if (nuc == 'ur') return const <String>{'c', 'sc'}.contains(onset);
      if (nuc == 'ar') return const <String>{'c', 'st'}.contains(onset);
      return false;
    case 'z':
      return false;
    case 'c':
      return (nuc == 'ar' && onset == 'sc') ||
          (nuc == 'or' && onset == 'f') ||
          (nuc == 'er' && onset == 'm');
    case 'd':
      if (nuc == 'ar') {
        return const <String>{'t', 'w', 'h', 'c', 'y', 'l', 'b'}
            .contains(onset);
      }
      if (nuc == 'or') {
        return const <String>{'w', 'l', 'c', 'f', 'sw'}.contains(onset);
      }
      if (nuc == 'er') return const <String>{'n', 'h'}.contains(onset);
      if (nuc == 'ir') return const <String>{'b', 'th'}.contains(onset);
      if (nuc == 'ur') return const <String>{'c', 't', 'st'}.contains(onset);
      return false;
    case 'f':
    case 'ph':
      if (nuc == 'ar') return const <String>{'dw', 'sc', 'wh'}.contains(onset);
      if (nuc == 'ur') return const <String>{'t', 's'}.contains(onset);
      if (nuc == 'er') return const <String>{'s', 'p'}.contains(onset);
      if (nuc == 'or') return onset == 'm';
      return false;
    case 't':
      if (nuc == 'ar') {
        return const <String>{
          'p',
          'h',
          'ch',
          'st',
          'sm',
          'd',
          'c',
          'f',
          'm',
          't',
          'w',
        }.contains(onset);
      }
      if (nuc == 'or') {
        return const <String>{'f', 'sp', 'sh', 's', 'p', 'm'}.contains(onset);
      }
      if (nuc == 'er') return onset == 'p';
      if (nuc == 'ir') {
        return const <String>{'d', 'f', 'sh', 'sk', 'squ'}.contains(onset);
      }
      if (nuc == 'ur') return const <String>{'h', 'c', 'bl'}.contains(onset);
      return false;
    case 'th':
      return const <String>{'or', 'ar', 'ir'}.contains(nuc) &&
          const <String>{'n', 'f', 'w', 'b', 'm', 'g'}.contains(onset);
    case 'ch':
      if (nuc == 'or') return const <String>{'t', 'p', 'sc'}.contains(onset);
      if (nuc == 'ar') return const <String>{'m', '', 'st'}.contains(onset);
      if (nuc == 'er') return onset == 'p';
      if (nuc == 'ur') return onset == 'ch';
      if (nuc == 'ir') return onset == 'b';
      return false;
    case 'sh':
      return nuc == 'ar' && const <String>{'h', 'm'}.contains(onset);
    case 'l':
    case 'r':
    case 'n':
      return true;
    case 'ng':
      return false;
    default:
      return false;
  }
}

/// 多音节词干生成: 尾音节按派生后缀类生成 (尾 coda 类 +
/// 尾元音类 + 尾 onset 类 + 前置音节重量), 不查词表。
/// -ili (family/sicily/emily/cecily/verily/merrily/
/// happily/easily/busily/lazily/cozily/dizzily/sillily/
/// jollily) 与 -ly/-oly (italy/anomaly/monopoly/
/// melancholy/neighborly/orderly), -ami/-emy/-omy
/// (origami/salami/tsunami/enemy/academy/anatomy/
/// economy/astronomy), -cribe/-sorb/-turb (describe/
/// absorb/disturb/perturb/suburb), -asy/-esy/-ousy
/// (fantasy/courtesy/jealousy/heresy), -acy (accuracy/
/// privacy/delicacy/intimacy/legacy/diplomacy), -ency
/// (agency/urgency/currency/frequency/emergency), -ogy
/// (biology/strategy/energy/allergy), -athy (sympathy/
/// apathy/empathy/antipathy/telepathy), -ony/-any
/// (symphony/harmony/ceremony/company/accompany/irony),
/// -ify (verify/identify/classify/simplify/qualify/
/// modify/notify), -ory/-ery (history/mystery/victory/
/// factory/memory/category), -ply/-mbly/-fully/-try/
/// -stry/-edge (multiply/assembly/awfully/poetry/
/// symmetry/geometry/industry/ministry/registry/
/// chemistry/forestry/knowledge/acknowledge), -ity
/// (quality/identity/activity/ninety), -brary/-fari
/// (library/safari) 类生成; threlami/vornili/miskili/
/// sarnili/threlili/torabi/velosi/zoragi 类根+尾尾音节
/// 组合不生成。
bool _polyStemDescriptive(String stem, List<(int, int, String)> nuclei) {
  final (int, int, String) last = nuclei.last;
  final String firstNuc = nuclei.first.$3;
  final String finalNuc = last.$3;
  String finalCoda = stem.substring(last.$2);
  if (finalCoda.length >= 2 &&
      finalCoda.endsWith('e') &&
      !'aeiou'.contains(finalCoda[finalCoda.length - 2])) {
    finalCoda = finalCoda.substring(0, finalCoda.length - 1);
  }
  if (_illegalCoda(finalCoda)) return false;
  final (int, int, String) prev = nuclei[nuclei.length - 2];
  final String between = stem.substring(prev.$2, last.$1);
  // 尾音节 onset: 前一核与尾核之间辅音串的尾段 (最大
  // onset 原则, scr/str/spl/spr/thr/shr 三 grapheme 簇
  // 与 digraph/双辅音 onset 整段取)。
  String finalOnset = '';
  if (between.isNotEmpty) {
    final List<String> toks = _graphemes(between);
    if (toks.length >= 3 &&
        const <String>{'scr', 'str', 'spl', 'spr', 'thr', 'shr'}
            .contains(toks.sublist(toks.length - 3).join())) {
      finalOnset = toks.sublist(toks.length - 3).join();
    } else if (toks.length >= 2 && toks[toks.length - 2] == toks.last) {
      finalOnset = toks.last;
    } else if (toks.length >= 2 &&
        _legalOnset(toks.sublist(toks.length - 2).join())) {
      finalOnset = toks.sublist(toks.length - 2).join();
    } else {
      finalOnset = toks.last;
    }
  }
  final String onset = stem.substring(0, nuclei.first.$1);
  final bool simpleOnset = onset.length <= 1 || _digraphOnsets.contains(onset);
  switch (finalCoda) {
    case 'l':
      if (finalNuc == 'i') {
        // -ili: 首核非 r 色, 首 onset 简单/digraph/空;
        // B10.1 between 簇按 onset 类生成: 单 grapheme/
        // 双写、thr/shr/chr 三 grapheme 簇、响音+阻塞
        // 音簇 (heartily rt/healthily lth/lengthily
        // ngth 类); 阻塞音簇 between (miskili sk 类)
        // 与 r 色首核 (vornili/sarnili 类) 不生成。
        final List<String> betweenToks = _graphemes(between);
        // B11.1 基尾簇 between 按类生成: th 附属簇
        // (north rth/warmth rmth/depth pth/breadth dth/
        // strength ngth/growth wth/stealth lth 类) 与
        // 响音+阻塞音簇 (heartily rt 类); r 色首核只在
        // 此类 between 下生成, 单 grapheme between 的
        // vornili/sarnili 类仍不生成; 阻塞音簇 between
        // (miskili sk 类) 不生成。
        final bool thAppendix = between.endsWith('th') &&
            betweenToks.length >= 2 &&
            betweenToks.length <= 3 &&
            _legalCoda(between) &&
            !_illegalCoda(between);
        final bool sonorantCluster = betweenToks.length >= 2 &&
            betweenToks.length <= 3 &&
            _sonorantRank(betweenToks.first) > 0 &&
            betweenToks.skip(1).every(_isObstruent);
        // C4 th 去配对枚举: th 附属/响音簇 between 不再按
        // 核+簇配对放行; 基 attested (strength/warmth/
        // heart 类) 才生成, nonce th 簇 (bormthili 类)
        // 与元音尾 -li (gorpthili 类) 不生成。
        final bool clusterBaseOk = _attestedStem(stem);
        final bool betweenOk =
            (betweenToks.length == 1 && (between != 'th' || clusterBaseOk)) ||
                (betweenToks.length == 2 && betweenToks[0] == betweenToks[1]) ||
                const <String>{'thr', 'shr', 'chr'}.contains(between) ||
                ((thAppendix || sonorantCluster) && clusterBaseOk);
        // 复杂 onset 只在 th 附属/响音簇 between 下生成
        // (breadth/strength/growth/stealth 类), 单
        // grapheme between 的 threlili 类仍不生成; r 色
        // 首核+th between (north/mirth 类) 生成, t/v/z
        // onset 根+尾不生成。
        final bool onsetOk = simpleOnset ||
            (_onsetOk(onset) &&
                ((thAppendix || sonorantCluster || between == 'th') &&
                    clusterBaseOk));
        final bool thBetween = between == 'th' &&
            clusterBaseOk &&
            simpleOnset &&
            !const <String>{'t', 'v', 'z'}.contains(onset);
        return betweenOk &&
            onsetOk &&
            (!_isRColored(firstNuc) ||
                ((thAppendix || sonorantCluster) && clusterBaseOk) ||
                thBetween);
      }
      if (finalNuc == 'a') {
        return nuclei.length >= 3 ||
            const <String>{'t', 'm', 'p', 'ch'}.contains(finalOnset);
      }
      if (finalNuc == 'o') {
        return nuclei.length >= 3 &&
            const <String>{'p', 'ch', 'm'}.contains(finalOnset);
      }
      if (_isRColored(finalNuc)) {
        return const <String>{'b', 'd'}.contains(finalOnset);
      }
      if (finalNuc == 'e') {
        // -ely (lonely/lovely/lively/timely/homely/comely/
        // shapely/stately 类) 尾音节生成。
        return const <String>{'n', 'v', 'm', 'p', 't'}.contains(finalOnset);
      }
      return false;
    case 'm':
      if (finalNuc == 'e') {
        return const <String>{'n', 'd'}.contains(finalOnset);
      }
      if (finalNuc == 'o') {
        return const <String>{'t', 'n'}.contains(finalOnset);
      }
      if (finalNuc == 'a') {
        // -ami 借词形: 全开音节, 简单 onset, 前置核
        // a/o/u/i (origami/salami/tsunami); threlami/
        // torami/velami 类不生成。
        return (simpleOnset || onset == 'ts') &&
            const <String>{'g', 'l', 'n'}.contains(finalOnset) &&
            !const <String>{
              'e',
              'ea',
              'ee',
              'ai',
              'ay',
              'oa',
              'oi',
              'oy',
              'oo',
              'ou',
              'ow',
              'au',
              'aw',
              'ew',
              'ue',
              'ui',
              'ie',
              'ei',
              'ey'
            }.contains(firstNuc) &&
            !_isRColored(firstNuc);
      }
      return false;
    case 'b':
      return (finalNuc == 'i' && finalOnset == 'scr') ||
          (finalNuc == 'or' && finalOnset == 's') ||
          (finalNuc == 'ur' && const <String>{'t', ''}.contains(finalOnset));
    case 's':
      if (finalNuc == 'a') return finalOnset == 't';
      if (finalNuc == 'e') {
        return finalOnset == 't' || (finalOnset == 'r' && firstNuc == 'e');
      }
      if (finalNuc == 'ou') return finalOnset == 'l';
      return false;
    case 'c':
      return finalNuc == 'a' &&
          (nuclei.length >= 3 ||
              const <String>{'v', 'c', 'm', 'g'}.contains(finalOnset));
    case 'nc':
    case 'ns':
      return finalNuc == 'e' &&
          (finalOnset == 'g' ||
              finalOnset == 'qu' ||
              (finalOnset == 'r' && firstNuc == 'ur'));
    case 'g':
      if (finalNuc == 'o') {
        return finalOnset == 'l' && (nuclei.length >= 3 || firstNuc == 'o');
      }
      if (finalNuc == 'e') return finalOnset == 't';
      if (finalNuc == 'er') {
        return const <String>{'n', 'l'}.contains(finalOnset);
      }
      return false;
    case 'n':
      if (finalNuc == 'i') {
        final List<String> betweenToks = _graphemes(between);
        final bool betweenOk = betweenToks.length == 1 ||
            (betweenToks.length == 2 && betweenToks[0] == betweenToks[1]);
        return betweenOk &&
            const <String>{'k', 't', 'ch', 'gu', 'n'}.contains(finalOnset) &&
            !_isRColored(firstNuc);
      }
      if (finalNuc == 'o') {
        return const <String>{'m', 'ph', 'b', 'g', 'n'}.contains(finalOnset) ||
            (finalOnset == 'l' &&
                const <String>{'o', 'e'}.contains(firstNuc)) ||
            (finalOnset == 'r' && firstNuc == 'i');
      }
      if (finalNuc == 'a') return finalOnset == 'p';
      return false;
    case 'f':
      if (finalNuc != 'i') return false;
      if (const <String>{'f', 't', 's', 'd', 'c', 'st'}.contains(finalOnset)) {
        return true;
      }
      if (finalOnset == 'r') {
        return const <String>{'e', 'a'}.contains(firstNuc);
      }
      if (finalOnset == 'l' || finalOnset == 'pl') {
        return between.endsWith('mpl') || firstNuc == 'a';
      }
      return false;
    case 'r':
      if (finalNuc == 'o') {
        return const <String>{'t', 'm', 'g'}.contains(finalOnset);
      }
      if (finalNuc == 'e' || finalNuc == 'er') return finalOnset == 't';
      return false;
    case 'pl':
      return finalNuc == 'i' && finalOnset == 't';
    case 'mbl':
      return finalNuc == 'e' && finalOnset == 's';
    case 'll':
      return finalNuc == 'u' && finalOnset == 'f';
    case 'tr':
      return finalNuc == 'e' &&
          const <String>{'t', 'm', ''}.contains(finalOnset);
    case 'str':
      return (finalNuc == 'u' && finalOnset == 'd') ||
          (finalNuc == 'i' &&
              const <String>{'n', 'g', 't', 'm'}.contains(finalOnset)) ||
          (finalNuc == 'e' && const <String>{'r', 'p'}.contains(finalOnset));
    case 'dg':
      return finalNuc == 'e' && finalOnset == 'l';
    case 't':
      if (finalNuc == 'i') {
        return const <String>{'l', 't', 'v', 'c'}.contains(finalOnset);
      }
      if (finalNuc == 'eigh') return true;
      if (finalNuc == 'e') return finalOnset == 'n' && prev.$3 == 'i';
      return false;
    case 'th':
      return finalNuc == 'a' && finalOnset == 'p';
    case 'sh':
      return finalNuc == 'i' &&
          const <String>{'n', 'l', 'r', 'gu', 'qu'}.contains(finalOnset);
    case '':
      if (finalNuc != 'ar') return false;
      if (finalOnset == 'r') return firstNuc == 'e';
      if (finalOnset == 'br') return firstNuc == 'i';
      if (finalOnset == 'f' || finalOnset == 't') return firstNuc == 'a';
      if (finalOnset == 'h') return nuclei.length >= 3;
      return false;
    default:
      return false;
  }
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

/// 粘连主体描述后缀 (B6.1): passwordless/tokenless/secretive
/// 类 rest 为派生后缀 (可链 less+ness/ful+ly/ize+ation) 时是
/// 描述构词, 不是绑定值; rest=后缀+不透明残留 (lessjtdupmne)
/// 剥链后有残留, 不在此放行, 仍走不透明判定。
bool _descriptiveSuffixRest(String rest) {
  const List<String> suffixes = <String>[
    'ization',
    'isation',
    'lessness',
    'fulness',
    'iveness',
    'ability',
    'ibility',
    'ational',
    'less',
    'ness',
    'ment',
    'ments',
    'tion',
    'sion',
    'able',
    'ible',
    'ously',
    'ively',
    'ally',
    'ical',
    'ship',
    'hood',
    'wise',
    'ful',
    'ous',
    'ive',
    'ity',
    'ies',
    'ize',
    'ise',
    'ized',
    'ised',
    'izing',
    'ising',
    'ing',
    'est',
    'ist',
    'ism',
    'dom',
    'ed',
    'er',
    'ly',
    'al',
    'ic',
    's',
    'es',
  ];
  String r = rest;
  bool stripped = false;
  while (r.isNotEmpty) {
    String? hit;
    for (final String suffix in suffixes) {
      if (r == suffix || r.endsWith(suffix)) {
        hit = suffix;
        break;
      }
    }
    if (hit == null) return false;
    stripped = true;
    r = r.substring(0, r.length - hit.length);
  }
  return stripped;
}

/// 整段是否真词条派生形 (secretaseliness->secretase):
/// 剥描述后缀链后核是真词条, 段内主体子串 (secret) 不
/// 作绑定主体误绑。
bool _attestedDerivative(String seg) {
  final Set<String> lemmas = quotaAttestedLemmas();
  if (lemmas.contains(seg)) return true;
  const List<String> suffixes = <String>[
    'liness',
    'lier',
    'liest',
    'ness',
    'less',
    'ful',
    'ing',
    'est',
    'ed',
    'er',
    'ly',
    'es',
    's',
  ];
  final Set<String> seen = <String>{seg};
  final List<String> queue = <String>[seg];
  int head = 0;
  while (head < queue.length) {
    final String current = queue[head++];
    for (final String suffix in suffixes) {
      if (!current.endsWith(suffix) || current.length <= suffix.length + 2) {
        continue;
      }
      final String candidate =
          current.substring(0, current.length - suffix.length);
      if (lemmas.contains(candidate)) return true;
      if (seen.add(candidate)) queue.add(candidate);
    }
  }
  return false;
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
        if (_segmentValue(next, weak: weak) || _opaqueAlphaValue(next)) {
          return true;
        }
      }
      continue;
    }
    // 整段真词条派生形 (secretaseliness) 段内主体子串
    // 不作绑定主体; 主体段本身与邻接值判定不受影响。
    if (_attestedDerivative(seg)) continue;
    for (final String subject in _strongSubjects) {
      final int idx = seg.indexOf(subject);
      if (idx < 0) continue;
      final String rest = seg.substring(idx + subject.length);
      if (RegExp(r'^\d+$').hasMatch(rest) &&
          rest.length >= (idx == 0 ? 2 : 4)) {
        return true;
      }
      if (idx == 0 && rest.isNotEmpty && !_descriptiveSuffixRest(rest)) {
        if (_segmentValue(rest) || _opaqueAlphaValue(rest)) {
          return true;
        }
        // B8.3 粘连残留: rest 以描述后缀链开头 (ization/
        // isation/less/ness/ful/ive/ity/ize/ise/ing/ed/er/
        // ly/al/ic/s/es) 时剥链后残留走同一规范化判定,
        // 接缝簇 nj/jt 不得赚取合规分割
        // (passwordizationjtdupmne 类)。
        String residual = rest;
        bool strippedPrefix = false;
        bool changedPrefix = true;
        const List<String> prefixes = <String>[
          'ization',
          'isation',
          'lessness',
          'fulness',
          'iveness',
          'ability',
          'ibility',
          'ational',
          'less',
          'ness',
          'ment',
          'tion',
          'sion',
          'able',
          'ible',
          'ously',
          'ively',
          'ally',
          'ical',
          'ship',
          'hood',
          'wise',
          'ful',
          'ous',
          'ive',
          'ity',
          'ies',
          'ize',
          'ise',
          'ized',
          'ised',
          'izing',
          'ising',
          'ing',
          'est',
          'ist',
          'ism',
          'dom',
          'ed',
          'er',
          'ly',
          'al',
          'ic',
          'es',
          's',
        ];
        while (changedPrefix) {
          changedPrefix = false;
          for (final String prefix in prefixes) {
            if (residual.length > prefix.length &&
                residual.startsWith(prefix)) {
              residual = residual.substring(prefix.length);
              strippedPrefix = true;
              changedPrefix = true;
              break;
            }
          }
        }
        if (strippedPrefix &&
            residual.isNotEmpty &&
            (_segmentValue(residual) || _opaqueAlphaValue(residual))) {
          return true;
        }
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

final RegExp _dashBinding = RegExp(
  '(?<![A-Za-z0-9])($_subjectAlt)'
  r'[-_]([A-Za-z][A-Za-z0-9._~+/=-]{1,127})',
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
  // 分段显式绑定 (password-eIIQrXSFgJ): 分段层小写化会丢
  // 不规则大小写信号, 在原文层按不透明判定补查; 描述段
  // (secret-window/secret-window-12345678) 词形合规放行。
  for (final Match m in _dashBinding.allMatches(text)) {
    if (!_placeholder(m.group(2)!) && _opaqueAlphaValue(m.group(2)!)) {
      return true;
    }
  }
  for (final Match m in _copulaBinding.allMatches(text)) {
    final String subject = m.group(1)!.toLowerCase();
    final String separator = m.group(2)!;
    final String value = m.group(4)!;
    if (_placeholder(value)) continue;
    final bool colon = separator.contains(':');
    final bool explicit = m.group(3) != null ||
        RegExp(r'[:\-—|]|\b(?:is|equals|was)\b', caseSensitive: false)
            .hasMatch(separator);
    if (_strongSubjects.contains(subject)) {
      // B5.1 路径分离: 冒号显式绑定非占位值直接拦 (与赋值/
      // JSON 同口径); 系词/邻接/分段经不透明判定, 描述词
      // 放行。数字形仍走值形门 + 邻接描述复合例外。
      if (colon) return true;
      if (_opaqueAlphaValue(value)) return true;
      // 纯字母描述词已过不透明判定, 不再经旧元音比门
      // (password strengths 类元音贫描述词照显)。
      if (!RegExp(r'\d').hasMatch(value)) continue;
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
    } else if (colon && subject != 'auth' && subject != 'oauth') {
      // 弱主体冒号显式绑定同拦 (session: zxcvbnm); auth:
      // 绑定为 #303 同口径已知限制, 不在此扩。
      return true;
    } else if (_opaqueAlphaValue(value)) {
      return true;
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
  0xAD,
  0xAD,
  0x300,
  0x36F,
  0x483,
  0x489,
  0x591,
  0x5BD,
  0x5BF,
  0x5BF,
  0x5C1,
  0x5C2,
  0x5C4,
  0x5C5,
  0x5C7,
  0x5C7,
  0x600,
  0x605,
  0x610,
  0x61A,
  0x61C,
  0x61C,
  0x64B,
  0x65F,
  0x670,
  0x670,
  0x6D6,
  0x6DD,
  0x6DF,
  0x6E4,
  0x6E7,
  0x6E8,
  0x6EA,
  0x6ED,
  0x70F,
  0x70F,
  0x711,
  0x711,
  0x730,
  0x74A,
  0x7A6,
  0x7B0,
  0x7EB,
  0x7F3,
  0x7FD,
  0x7FD,
  0x816,
  0x819,
  0x81B,
  0x823,
  0x825,
  0x827,
  0x829,
  0x82D,
  0x859,
  0x85B,
  0x890,
  0x891,
  0x898,
  0x89F,
  0x8CA,
  0x902,
  0x93A,
  0x93A,
  0x93C,
  0x93C,
  0x941,
  0x948,
  0x94D,
  0x94D,
  0x951,
  0x957,
  0x962,
  0x963,
  0x981,
  0x981,
  0x9BC,
  0x9BC,
  0x9C1,
  0x9C4,
  0x9CD,
  0x9CD,
  0x9E2,
  0x9E3,
  0x9FE,
  0x9FE,
  0xA01,
  0xA02,
  0xA3C,
  0xA3C,
  0xA41,
  0xA42,
  0xA47,
  0xA48,
  0xA4B,
  0xA4D,
  0xA51,
  0xA51,
  0xA70,
  0xA71,
  0xA75,
  0xA75,
  0xA81,
  0xA82,
  0xABC,
  0xABC,
  0xAC1,
  0xAC5,
  0xAC7,
  0xAC8,
  0xACD,
  0xACD,
  0xAE2,
  0xAE3,
  0xAFA,
  0xAFF,
  0xB01,
  0xB01,
  0xB3C,
  0xB3C,
  0xB3F,
  0xB3F,
  0xB41,
  0xB44,
  0xB4D,
  0xB4D,
  0xB55,
  0xB56,
  0xB62,
  0xB63,
  0xB82,
  0xB82,
  0xBC0,
  0xBC0,
  0xBCD,
  0xBCD,
  0xC00,
  0xC00,
  0xC04,
  0xC04,
  0xC3C,
  0xC3C,
  0xC3E,
  0xC40,
  0xC46,
  0xC48,
  0xC4A,
  0xC4D,
  0xC55,
  0xC56,
  0xC62,
  0xC63,
  0xC81,
  0xC81,
  0xCBC,
  0xCBC,
  0xCBF,
  0xCBF,
  0xCC6,
  0xCC6,
  0xCCC,
  0xCCD,
  0xCE2,
  0xCE3,
  0xD00,
  0xD01,
  0xD3B,
  0xD3C,
  0xD41,
  0xD44,
  0xD4D,
  0xD4D,
  0xD62,
  0xD63,
  0xD81,
  0xD81,
  0xDCA,
  0xDCA,
  0xDD2,
  0xDD4,
  0xDD6,
  0xDD6,
  0xE31,
  0xE31,
  0xE34,
  0xE3A,
  0xE47,
  0xE4E,
  0xEB1,
  0xEB1,
  0xEB4,
  0xEBC,
  0xEC8,
  0xECE,
  0xF18,
  0xF19,
  0xF35,
  0xF35,
  0xF37,
  0xF37,
  0xF39,
  0xF39,
  0xF71,
  0xF7E,
  0xF80,
  0xF84,
  0xF86,
  0xF87,
  0xF8D,
  0xF97,
  0xF99,
  0xFBC,
  0xFC6,
  0xFC6,
  0x102D,
  0x1030,
  0x1032,
  0x1037,
  0x1039,
  0x103A,
  0x103D,
  0x103E,
  0x1058,
  0x1059,
  0x105E,
  0x1060,
  0x1071,
  0x1074,
  0x1082,
  0x1082,
  0x1085,
  0x1086,
  0x108D,
  0x108D,
  0x109D,
  0x109D,
  0x135D,
  0x135F,
  0x1712,
  0x1714,
  0x1732,
  0x1733,
  0x1752,
  0x1753,
  0x1772,
  0x1773,
  0x17B4,
  0x17B5,
  0x17B7,
  0x17BD,
  0x17C6,
  0x17C6,
  0x17C9,
  0x17D3,
  0x17DD,
  0x17DD,
  0x180B,
  0x180F,
  0x1885,
  0x1886,
  0x18A9,
  0x18A9,
  0x1920,
  0x1922,
  0x1927,
  0x1928,
  0x1932,
  0x1932,
  0x1939,
  0x193B,
  0x1A17,
  0x1A18,
  0x1A1B,
  0x1A1B,
  0x1A56,
  0x1A56,
  0x1A58,
  0x1A5E,
  0x1A60,
  0x1A60,
  0x1A62,
  0x1A62,
  0x1A65,
  0x1A6C,
  0x1A73,
  0x1A7C,
  0x1A7F,
  0x1A7F,
  0x1AB0,
  0x1ACE,
  0x1B00,
  0x1B03,
  0x1B34,
  0x1B34,
  0x1B36,
  0x1B3A,
  0x1B3C,
  0x1B3C,
  0x1B42,
  0x1B42,
  0x1B6B,
  0x1B73,
  0x1B80,
  0x1B81,
  0x1BA2,
  0x1BA5,
  0x1BA8,
  0x1BA9,
  0x1BAB,
  0x1BAD,
  0x1BE6,
  0x1BE6,
  0x1BE8,
  0x1BE9,
  0x1BED,
  0x1BED,
  0x1BEF,
  0x1BF1,
  0x1C2C,
  0x1C33,
  0x1C36,
  0x1C37,
  0x1CD0,
  0x1CD2,
  0x1CD4,
  0x1CE0,
  0x1CE2,
  0x1CE8,
  0x1CED,
  0x1CED,
  0x1CF4,
  0x1CF4,
  0x1CF8,
  0x1CF9,
  0x1DC0,
  0x1DFF,
  0x200B,
  0x200F,
  0x202A,
  0x202E,
  0x2060,
  0x2064,
  0x2066,
  0x206F,
  0x20D0,
  0x20F0,
  0x2CEF,
  0x2CF1,
  0x2D7F,
  0x2D7F,
  0x2DE0,
  0x2DFF,
  0x302A,
  0x302D,
  0x3099,
  0x309A,
  0xA66F,
  0xA672,
  0xA674,
  0xA67D,
  0xA69E,
  0xA69F,
  0xA6F0,
  0xA6F1,
  0xA802,
  0xA802,
  0xA806,
  0xA806,
  0xA80B,
  0xA80B,
  0xA825,
  0xA826,
  0xA82C,
  0xA82C,
  0xA8C4,
  0xA8C5,
  0xA8E0,
  0xA8F1,
  0xA8FF,
  0xA8FF,
  0xA926,
  0xA92D,
  0xA947,
  0xA951,
  0xA980,
  0xA982,
  0xA9B3,
  0xA9B3,
  0xA9B6,
  0xA9B9,
  0xA9BC,
  0xA9BD,
  0xA9E5,
  0xA9E5,
  0xAA29,
  0xAA2E,
  0xAA31,
  0xAA32,
  0xAA35,
  0xAA36,
  0xAA43,
  0xAA43,
  0xAA4C,
  0xAA4C,
  0xAA7C,
  0xAA7C,
  0xAAB0,
  0xAAB0,
  0xAAB2,
  0xAAB4,
  0xAAB7,
  0xAAB8,
  0xAABE,
  0xAABF,
  0xAAC1,
  0xAAC1,
  0xAAEC,
  0xAAED,
  0xAAF6,
  0xAAF6,
  0xABE5,
  0xABE5,
  0xABE8,
  0xABE8,
  0xABED,
  0xABED,
  0xFB1E,
  0xFB1E,
  0xFE00,
  0xFE0F,
  0xFE20,
  0xFE2F,
  0xFEFF,
  0xFEFF,
  0xFFF9,
  0xFFFB,
  0x101FD,
  0x101FD,
  0x102E0,
  0x102E0,
  0x10376,
  0x1037A,
  0x10A01,
  0x10A03,
  0x10A05,
  0x10A06,
  0x10A0C,
  0x10A0F,
  0x10A38,
  0x10A3A,
  0x10A3F,
  0x10A3F,
  0x10AE5,
  0x10AE6,
  0x10D24,
  0x10D27,
  0x10EAB,
  0x10EAC,
  0x10EFD,
  0x10EFF,
  0x10F46,
  0x10F50,
  0x10F82,
  0x10F85,
  0x11001,
  0x11001,
  0x11038,
  0x11046,
  0x11070,
  0x11070,
  0x11073,
  0x11074,
  0x1107F,
  0x11081,
  0x110B3,
  0x110B6,
  0x110B9,
  0x110BA,
  0x110BD,
  0x110BD,
  0x110C2,
  0x110C2,
  0x110CD,
  0x110CD,
  0x11100,
  0x11102,
  0x11127,
  0x1112B,
  0x1112D,
  0x11134,
  0x11173,
  0x11173,
  0x11180,
  0x11181,
  0x111B6,
  0x111BE,
  0x111C9,
  0x111CC,
  0x111CF,
  0x111CF,
  0x1122F,
  0x11231,
  0x11234,
  0x11234,
  0x11236,
  0x11237,
  0x1123E,
  0x1123E,
  0x11241,
  0x11241,
  0x112DF,
  0x112DF,
  0x112E3,
  0x112EA,
  0x11300,
  0x11301,
  0x1133B,
  0x1133C,
  0x11340,
  0x11340,
  0x11366,
  0x1136C,
  0x11370,
  0x11374,
  0x11438,
  0x1143F,
  0x11442,
  0x11444,
  0x11446,
  0x11446,
  0x1145E,
  0x1145E,
  0x114B3,
  0x114B8,
  0x114BA,
  0x114BA,
  0x114BF,
  0x114C0,
  0x114C2,
  0x114C3,
  0x115B2,
  0x115B5,
  0x115BC,
  0x115BD,
  0x115BF,
  0x115C0,
  0x115DC,
  0x115DD,
  0x11633,
  0x1163A,
  0x1163D,
  0x1163D,
  0x1163F,
  0x11640,
  0x116AB,
  0x116AB,
  0x116AD,
  0x116AD,
  0x116B0,
  0x116B5,
  0x116B7,
  0x116B7,
  0x1171D,
  0x1171F,
  0x11722,
  0x11725,
  0x11727,
  0x1172B,
  0x1182F,
  0x11837,
  0x11839,
  0x1183A,
  0x1193B,
  0x1193C,
  0x1193E,
  0x1193E,
  0x11943,
  0x11943,
  0x119D4,
  0x119D7,
  0x119DA,
  0x119DB,
  0x119E0,
  0x119E0,
  0x11A01,
  0x11A0A,
  0x11A33,
  0x11A38,
  0x11A3B,
  0x11A3E,
  0x11A47,
  0x11A47,
  0x11A51,
  0x11A56,
  0x11A59,
  0x11A5B,
  0x11A8A,
  0x11A96,
  0x11A98,
  0x11A99,
  0x11C30,
  0x11C36,
  0x11C38,
  0x11C3D,
  0x11C3F,
  0x11C3F,
  0x11C92,
  0x11CA7,
  0x11CAA,
  0x11CB0,
  0x11CB2,
  0x11CB3,
  0x11CB5,
  0x11CB6,
  0x11D31,
  0x11D36,
  0x11D3A,
  0x11D3A,
  0x11D3C,
  0x11D3D,
  0x11D3F,
  0x11D45,
  0x11D47,
  0x11D47,
  0x11D90,
  0x11D91,
  0x11D95,
  0x11D95,
  0x11D97,
  0x11D97,
  0x11EF3,
  0x11EF4,
  0x11F00,
  0x11F01,
  0x11F36,
  0x11F3A,
  0x11F40,
  0x11F40,
  0x11F42,
  0x11F42,
  0x13430,
  0x13440,
  0x13447,
  0x13455,
  0x16AF0,
  0x16AF4,
  0x16B30,
  0x16B36,
  0x16F4F,
  0x16F4F,
  0x16F8F,
  0x16F92,
  0x16FE4,
  0x16FE4,
  0x1BC9D,
  0x1BC9E,
  0x1BCA0,
  0x1BCA3,
  0x1CF00,
  0x1CF2D,
  0x1CF30,
  0x1CF46,
  0x1D167,
  0x1D169,
  0x1D173,
  0x1D182,
  0x1D185,
  0x1D18B,
  0x1D1AA,
  0x1D1AD,
  0x1D242,
  0x1D244,
  0x1DA00,
  0x1DA36,
  0x1DA3B,
  0x1DA6C,
  0x1DA75,
  0x1DA75,
  0x1DA84,
  0x1DA84,
  0x1DA9B,
  0x1DA9F,
  0x1DAA1,
  0x1DAAF,
  0x1E000,
  0x1E006,
  0x1E008,
  0x1E018,
  0x1E01B,
  0x1E021,
  0x1E023,
  0x1E024,
  0x1E026,
  0x1E02A,
  0x1E08F,
  0x1E08F,
  0x1E130,
  0x1E136,
  0x1E2AE,
  0x1E2AE,
  0x1E2EC,
  0x1E2EF,
  0x1E4EC,
  0x1E4EF,
  0x1E8D0,
  0x1E8D6,
  0x1E944,
  0x1E94A,
  0xE0001,
  0xE0001,
  0xE0020,
  0xE007F,
  0xE0100,
  0xE01EF,
];

const Map<int, String> _modifierFold = <int, String>{
  0xB2: '2',
  0xB3: '3',
  0xB9: '1',
  0x2B0: 'h',
  0x2B2: 'j',
  0x2B3: 'r',
  0x2B7: 'w',
  0x2B8: 'y',
  0x2D8: ' ',
  0x2D9: ' ',
  0x2DA: ' ',
  0x2DB: ' ',
  0x2DC: ' ',
  0x2DD: ' ',
  0x2E1: 'l',
  0x2E2: 's',
  0x2E3: 'x',
  0x1D2C: 'A',
  0x1D2E: 'B',
  0x1D30: 'D',
  0x1D31: 'E',
  0x1D33: 'G',
  0x1D34: 'H',
  0x1D35: 'I',
  0x1D36: 'J',
  0x1D37: 'K',
  0x1D38: 'L',
  0x1D39: 'M',
  0x1D3A: 'N',
  0x1D3C: 'O',
  0x1D3E: 'P',
  0x1D3F: 'R',
  0x1D40: 'T',
  0x1D41: 'U',
  0x1D42: 'W',
  0x1D43: 'a',
  0x1D47: 'b',
  0x1D48: 'd',
  0x1D49: 'e',
  0x1D4D: 'g',
  0x1D4F: 'k',
  0x1D50: 'm',
  0x1D52: 'o',
  0x1D56: 'p',
  0x1D57: 't',
  0x1D58: 'u',
  0x1D5B: 'v',
  0x1D62: 'i',
  0x1D63: 'r',
  0x1D64: 'u',
  0x1D65: 'v',
  0x2071: 'i',
  0x207F: 'n',
  0x2090: 'a',
  0x2091: 'e',
  0x2092: 'o',
  0x2093: 'x',
  0x2095: 'h',
  0x2096: 'k',
  0x2097: 'l',
  0x2098: 'm',
  0x2099: 'n',
  0x209A: 'p',
  0x209B: 's',
  0x209C: 't',
  0x2100: 'a/c',
  0x2101: 'a/s',
  0x2102: 'C',
  0x2105: 'c/o',
  0x2106: 'c/u',
  0x210A: 'g',
  0x210B: 'H',
  0x210C: 'H',
  0x210D: 'H',
  0x210E: 'h',
  0x2110: 'I',
  0x2111: 'I',
  0x2112: 'L',
  0x2113: 'l',
  0x2115: 'N',
  0x2116: 'No',
  0x2119: 'P',
  0x211A: 'Q',
  0x211B: 'R',
  0x211C: 'R',
  0x211D: 'R',
  0x2120: 'SM',
  0x2121: 'TEL',
  0x2122: 'TM',
  0x2124: 'Z',
  0x2128: 'Z',
  0x212A: 'K',
  0x212B: 'A',
  0x212C: 'B',
  0x212D: 'C',
  0x212F: 'e',
  0x2130: 'E',
  0x2131: 'F',
  0x2133: 'M',
  0x2134: 'o',
  0x2139: 'i',
  0x213B: 'FAX',
  0x2145: 'D',
  0x2146: 'd',
  0x2147: 'e',
  0x2148: 'i',
  0x2149: 'j',
  0x2C7C: 'j',
  0x2C7D: 'V',
  0xFE50: ',',
  0xFE52: '.',
  0xFE54: ';',
  0xFE55: ':',
  0xFE56: '?',
  0xFE57: '!',
  0xFE59: '(',
  0xFE5A: ')',
  0xFE5B: '{',
  0xFE5C: '}',
  0xFE5F: '#',
  0xFE60: '&',
  0xFE61: '*',
  0xFE62: '+',
  0xFE63: '-',
  0xFE64: '<',
  0xFE65: '>',
  0xFE66: '=',
  0xFE68: '\\',
  0xFE69: '\$',
  0xFE6A: '%',
  0xFE6B: '@',
  0x1F100: '0.',
  0x1F101: '0,',
  0x1F102: '1,',
  0x1F103: '2,',
  0x1F104: '3,',
  0x1F105: '4,',
  0x1F106: '5,',
  0x1F107: '6,',
  0x1F108: '7,',
  0x1F109: '8,',
  0x1F10A: '9,',
  0x1F110: '(A)',
  0x1F111: '(B)',
  0x1F112: '(C)',
  0x1F113: '(D)',
  0x1F114: '(E)',
  0x1F115: '(F)',
  0x1F116: '(G)',
  0x1F117: '(H)',
  0x1F118: '(I)',
  0x1F119: '(J)',
  0x1F11A: '(K)',
  0x1F11B: '(L)',
  0x1F11C: '(M)',
  0x1F11D: '(N)',
  0x1F11E: '(O)',
  0x1F11F: '(P)',
  0x1F120: '(Q)',
  0x1F121: '(R)',
  0x1F122: '(S)',
  0x1F123: '(T)',
  0x1F124: '(U)',
  0x1F125: '(V)',
  0x1F126: '(W)',
  0x1F127: '(X)',
  0x1F128: '(Y)',
  0x1F129: '(Z)',
  0x1F12B: 'C',
  0x1F12C: 'R',
  0x1F12D: 'CD',
  0x1F12E: 'WZ',
  0x1F130: 'A',
  0x1F131: 'B',
  0x1F132: 'C',
  0x1F133: 'D',
  0x1F134: 'E',
  0x1F135: 'F',
  0x1F136: 'G',
  0x1F137: 'H',
  0x1F138: 'I',
  0x1F139: 'J',
  0x1F13A: 'K',
  0x1F13B: 'L',
  0x1F13C: 'M',
  0x1F13D: 'N',
  0x1F13E: 'O',
  0x1F13F: 'P',
  0x1F140: 'Q',
  0x1F141: 'R',
  0x1F142: 'S',
  0x1F143: 'T',
  0x1F144: 'U',
  0x1F145: 'V',
  0x1F146: 'W',
  0x1F147: 'X',
  0x1F148: 'Y',
  0x1F149: 'Z',
  0x1F14A: 'HV',
  0x1F14B: 'MV',
  0x1F14C: 'SD',
  0x1F14D: 'SS',
  0x1F14E: 'PPV',
  0x1F14F: 'WC',
  0x1F16A: 'MC',
  0x1F16B: 'MD',
  0x1F16C: 'MR',
  0x1F190: 'DJ',
};

const Map<int, String> _confusableFold = <int, String>{
  0xD8: 'O',
  0xDF: 'ss',
  0xF8: 'o',
  0x111: 'd',
  0x127: 'h',
  0x131: 'i',
  0x142: 'l',
  0x14B: 'n',
  0x166: 'T',
  0x167: 't',
  0x192: 'f',
  0x1AB: 't',
  0x1AC: 'T',
  0x1AD: 't',
  0x251: 'a',
  0x261: 'g',
  0x262: 'G',
  0x26A: 'I',
  0x274: 'N',
  0x275: 'o',
  0x278: 'o',
  0x280: 'R',
  0x287: 't',
  0x288: 't',
  0x28F: 'Y',
  0x299: 'B',
  0x29C: 'H',
  0x29F: 'L',
  0x391: 'A',
  0x392: 'B',
  0x395: 'E',
  0x396: 'Z',
  0x397: 'H',
  0x398: 'O',
  0x399: 'I',
  0x39A: 'K',
  0x39C: 'M',
  0x39D: 'N',
  0x39F: 'O',
  0x3A0: 'N',
  0x3A1: 'P',
  0x3A3: 'E',
  0x3A4: 'T',
  0x3A5: 'Y',
  0x3A7: 'X',
  0x3A9: 'W',
  0x3B1: 'a',
  0x3B2: 'b',
  0x3B3: 'r',
  0x3B5: 'e',
  0x3B8: 'o',
  0x3B9: 'i',
  0x3BA: 'k',
  0x3BC: 'u',
  0x3BD: 'v',
  0x3BF: 'o',
  0x3C0: 'n',
  0x3C1: 'p',
  0x3C3: 'o',
  0x3C4: 't',
  0x3C5: 'u',
  0x3C7: 'x',
  0x3C9: 'w',
  0x405: 'S',
  0x406: 'I',
  0x408: 'J',
  0x410: 'A',
  0x412: 'B',
  0x415: 'E',
  0x417: '3',
  0x41A: 'K',
  0x41C: 'M',
  0x41D: 'H',
  0x41E: 'O',
  0x420: 'P',
  0x421: 'C',
  0x422: 'T',
  0x423: 'Y',
  0x425: 'X',
  0x42F: 'R',
  0x430: 'a',
  0x432: 'b',
  0x435: 'e',
  0x43A: 'k',
  0x43C: 'm',
  0x43D: 'h',
  0x43E: 'o',
  0x43F: 'n',
  0x440: 'p',
  0x441: 'c',
  0x442: 't',
  0x443: 'y',
  0x445: 'x',
  0x455: 's',
  0x456: 'i',
  0x458: 'j',
  0x4E8: 'O',
  0x4E9: 'o',
  0x531: 'A',
  0x532: 'B',
  0x535: 'E',
  0x537: 'E',
  0x53B: 'I',
  0x53C: 'K',
  0x53D: 'X',
  0x53E: 'O',
  0x53F: 'K',
  0x540: 'H',
  0x541: 'J',
  0x542: 'N',
  0x543: 'J',
  0x544: 'M',
  0x545: 'Y',
  0x546: 'N',
  0x547: '2',
  0x548: 'O',
  0x549: '9',
  0x54A: 'P',
  0x54B: '9',
  0x54C: 'N',
  0x54D: 'U',
  0x54E: 'V',
  0x54F: 'T',
  0x550: 'R',
  0x555: 'O',
  0x556: 'F',
  0x561: 'a',
  0x565: 'e',
  0x569: 'j',
  0x56B: 'i',
  0x56C: 'k',
  0x56D: 'x',
  0x56E: 'o',
  0x56F: 'k',
  0x570: 'h',
  0x571: 'j',
  0x572: 'n',
  0x573: 'j',
  0x574: 'm',
  0x575: 'j',
  0x576: 'n',
  0x577: '2',
  0x578: 'o',
  0x579: '9',
  0x57A: 'p',
  0x57B: '9',
  0x57C: 'n',
  0x57D: 'u',
  0x57E: 'v',
  0x57F: 't',
  0x580: 'r',
  0x581: 'g',
  0x582: 'w',
  0x583: 'p',
  0x584: 'q',
  0x585: 'o',
  0x586: 'f',
  0x13A0: 'D',
  0x13A2: 'I',
  0x13AA: 'A',
  0x13AC: 'E',
  0x13AD: 'H',
  0x13AE: 'H',
  0x13AF: 'H',
  0x13B0: 'H',
  0x13B1: 'H',
  0x13B2: 'H',
  0x13B3: 'W',
  0x13B4: 'W',
  0x13B5: 'W',
  0x13B6: 'W',
  0x13B7: 'W',
  0x13B8: 'W',
  0x13B9: 'W',
  0x13BA: 'W',
  0x13BB: 'W',
  0x13BC: 'W',
  0x13BD: 'W',
  0x13BE: 'W',
  0x13BF: 'W',
  0x13C0: 'L',
  0x13C1: 'N',
  0x13C2: 'H',
  0x13C3: 'Z',
  0x13C4: 'O',
  0x13C5: 'V',
  0x13C6: 'G',
  0x13C7: 'S',
  0x13C8: 'D',
  0x13C9: 'V',
  0x13CA: 'U',
  0x13CB: 'P',
  0x13CC: 'U',
  0x13CD: 'S',
  0x13CE: 'S',
  0x13CF: 'I',
  0x13D0: 'S',
  0x13D1: 'S',
  0x13D2: 'S',
  0x13D3: 'S',
  0x13D4: 'W',
  0x13D5: 'S',
  0x13D6: 'T',
  0x13D7: 'D',
  0x13D8: 'T',
  0x13D9: 'D',
  0x13DA: 'S',
  0x13DB: 'S',
  0x13DC: 'D',
  0x13DD: 'L',
  0x13DE: 'L',
  0x13DF: 'C',
  0x13E0: 'G',
  0x13E1: 'Q',
  0x13E2: 'P',
  0x13E3: 'G',
  0x13E4: 'S',
  0x13E5: 'S',
  0x13E6: 'S',
  0x13E7: 'S',
  0x13E8: 'S',
  0x13E9: 'W',
  0x13EA: 'W',
  0x13EB: 'W',
  0x13EC: 'W',
  0x13ED: 'W',
  0x13EE: 'W',
  0x13EF: 'Y',
  0x13F0: 'Y',
  0x13F1: 'Y',
  0x13F2: 'Y',
  0x13F3: 'Y',
  0x13F4: 'Y',
  0x13F5: 'Y',
  0x13F6: 'Y',
  0x13F7: 'Y',
  0x13F8: 'Y',
  0x13F9: 'Y',
  0x13FA: 'Y',
  0x13FB: 'Y',
  0x13FC: 'Y',
  0x13FD: 'Y',
  0x13FE: 'Y',
  0x13FF: 'Y',
  0x1D00: 'A',
  0x1D01: 'B',
  0x1D04: 'C',
  0x1D05: 'D',
  0x1D07: 'E',
  0x1D0A: 'J',
  0x1D0B: 'K',
  0x1D0D: 'M',
  0x1D0F: 'O',
  0x1D18: 'P',
  0x1D1B: 'T',
  0x1D1C: 'U',
  0x1D20: 'V',
  0x1D21: 'W',
  0x1D22: 'Z',
  0x3C2: 'o',
  0x3C6: 'o',
  0x3D0: 'b',
  0x3D1: 'o',
  0x3D2: 'Y',
  0x3D5: 'o',
  0x3D6: 'n',
  0x3DD: 'F',
  0x3DF: 'q',
  0x3F0: 'k',
  0x3F1: 'p',
  0x3F2: 'c',
  0x3F3: 'j',
  0x3F4: 'O',
  0x3F5: 'e',
  0x17F: 's',
  0x1E9E: 'SS',
  0xA730: 'F',
  0xA731: 'S',
  0xA7AF: 'Q',
  0xFB00: 'ff',
  0xFB01: 'fi',
  0xFB02: 'fl',
  0xFB03: 'ffi',
  0xFB04: 'ffl',
  0xFB05: 'st',
  0xFB06: 'st',
  0xFF10: '0',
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
