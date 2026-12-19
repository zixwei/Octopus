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

  String get accountText =>
      accountRef.isEmpty ? tr('未知账号') : accountRef;

  /// 重置倒计时; 缺失/不可解析未知, 已过明示不假装未重置。
  String resetText({DateTime? now}) {
    final DateTime? at = resetAt;
    if (at == null) return tr('未知');
    final Duration left = at.difference(now ?? DateTime.now());
    if (left.isNegative) return tr('重置时间已过');
    if (left.inDays >= 1) {
      return trf('{0}天{1}小时后重置',
          <Object?>[left.inDays, left.inHours % 24]);
    }
    if (left.inHours >= 1) {
      return trf('{0}小时{1}分后重置',
          <Object?>[left.inHours, left.inMinutes % 60]);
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
/// Bearer 收紧为令牌形尾巴 (M-a): 描述性 "Bearer <redacted> ..."
/// 不降级, Bearer + >=16 位令牌字符才命中。
String _awsPrefixPattern(String prefix) =>
    prefix.split('').join(r'[-_.\s]?');

final RegExp _secretShaped = RegExp(
  r'(-----begin [a-z ]*private key-----|'
  r'\b(?:sk|rk|pk)[-_](?:live|test|proj)?[-_]?[A-Za-z0-9]{8,}|'
  r'\bsk-(?:ant|proj)-[A-Za-z0-9_\-]{8,}|'
  r'\bgh[pousr]_[A-Za-z0-9]+|\bgithub_pat_[A-Za-z0-9_]+|'
  r'\bxox[baprs]-[A-Za-z0-9\-]{10,}|'
  '(?:^|[^A-Za-z0-9])(?:'
  '${<String>['ABIA', 'ACCA', 'AGPA', 'AIDA', 'AIPA', 'AKIA', 'ANPA', 'ANVA', 'APKA', 'AROA', 'ASCA', 'ASIA'].map(_awsPrefixPattern).join('|')}'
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
  // B3.1 无 scheme userinfo 两形 (冒号/等号), 对齐 #303 L152-155。
  r'(?:^|[^A-Za-z0-9_.\-])[^/@\s:=]{1,64}[:=][^/@\s]{1,128}@[A-Za-z0-9.\-]+|'
  r'\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}|'
  r'\bfw_[A-Za-z0-9_\-]{8,}|\bBearer\s+[A-Za-z0-9._~+/=\-]{16,})',
  caseSensitive: false,
);

/// B3.3 单管线规范化 (筛查专用, 显示原文不改写): 全角折叠、
/// 格式/零宽/软连字符/组合符剥离、同形字折叠, 再有界解码
/// (百分号/%u/\\u/\\x/HTML 数值实体, 固定点最多 4 轮) 后重折叠。
/// 与 #303 _normalize/_screen_variants 同口径 (Dart 无 NFKD,
/// 以全角区+连字表+同形表覆盖强形相关折叠面)。
const Map<int, String> _confusableFold = <int, String>{
  // Cyrillic
  0x0410: 'A', 0x0412: 'B', 0x0421: 'C', 0x0415: 'E', 0x041D: 'H',
  0x041A: 'K', 0x041C: 'M', 0x041E: 'O', 0x0420: 'P', 0x0422: 'T',
  0x0425: 'X', 0x0405: 'S', 0x0406: 'I', 0x0408: 'J', 0x0430: 'a',
  0x0441: 'c', 0x0435: 'e', 0x043E: 'o', 0x0440: 'p', 0x0445: 'x',
  0x0443: 'y', 0x043A: 'k', 0x043C: 'm', 0x043D: 'h', 0x0455: 's',
  0x0456: 'i', 0x0458: 'j', 0x0442: 't', 0x0432: 'b', 0x043F: 'n',
  0x0423: 'Y', 0x042F: 'R', 0x0417: '3',
  // Greek
  0x0391: 'A', 0x0392: 'B', 0x0395: 'E', 0x0397: 'H', 0x0399: 'I',
  0x039A: 'K', 0x039C: 'M', 0x039D: 'N', 0x039F: 'O', 0x03A1: 'P',
  0x03A4: 'T', 0x03A7: 'X', 0x0396: 'Z', 0x03B1: 'a', 0x03B5: 'e',
  0x03B9: 'i', 0x03BA: 'k', 0x03BC: 'u', 0x03BD: 'v', 0x03BF: 'o',
  0x03C1: 'p', 0x03C4: 't', 0x03C7: 'x', 0x03C5: 'u', 0x03C9: 'w',
  0x03C3: 'o', 0x03C0: 'n', 0x03B8: 'o', 0x03A5: 'Y', 0x03A9: 'W',
  0x03A3: 'E', 0x03A0: 'N', 0x0398: 'O',
  // Latin lookalikes / ligatures / sharp s
  0x0251: 'a', 0x0275: 'o', 0x04E9: 'o', 0x04E8: 'O', 0x0278: 'o',
  0x0261: 'g', 0x026A: 'I', 0x029F: 'L', 0x0280: 'R', 0x0167: 't',
  0x0166: 'T', 0x01AD: 't', 0x01AC: 'T', 0x0288: 't', 0x00DF: 'ss',
  0x01AB: 't', 0x0287: 't', 0x00F8: 'o', 0x00D8: 'O', 0x0142: 'l',
  0x0111: 'd', 0x0127: 'h', 0x0131: 'i', 0x014B: 'n', 0x0192: 'f',
  0x028F: 'Y', 0x0299: 'B', 0x029C: 'H', 0x0274: 'N', 0x1D0F: 'O',
  0x1D18: 'P', 0x1D1B: 'T', 0x1D20: 'V', 0x1D21: 'W', 0x1D22: 'Z',
  0x1D04: 'C', 0x1D05: 'D', 0x1D07: 'E', 0xA730: 'F', 0x1D33: 'K',
  0x1D0D: 'M', 0xA731: 'S',
  0xFB00: 'ff', 0xFB01: 'fi', 0xFB02: 'fl', 0xFB03: 'ffi',
  0xFB04: 'ffl', 0xFB05: 'st', 0xFB06: 'st',
  // Armenian
  0x0561: 'a', 0x0565: 'e', 0x056B: 'i', 0x056F: 'k', 0x0574: 'm',
  0x0576: 'n', 0x0578: 'o', 0x057A: 'p', 0x057D: 'u', 0x057F: 't',
  0x0580: 'r', 0x0581: 'g', 0x0582: 'w', 0x0583: 'p', 0x0584: 'q',
  0x0585: 'o', 0x0586: 'f', 0x0570: 'h', 0x0571: 'j', 0x0572: 'n',
  0x0569: 'j', 0x0575: 'j', 0x0577: '2', 0x0579: '9', 0x057B: '9',
  0x057C: 'n', 0x057E: 'v', 0x056D: 'x', 0x056E: 'o', 0x056C: 'k',
  0x0531: 'A', 0x0532: 'B', 0x0535: 'E', 0x0537: 'E', 0x053B: 'I',
  0x053F: 'K', 0x0544: 'M', 0x0546: 'N', 0x0548: 'O', 0x054A: 'P',
  0x054F: 'T', 0x0550: 'R', 0x0555: 'O', 0x0556: 'F', 0x0540: 'H',
  0x0541: 'J', 0x0542: 'N', 0x0543: 'J', 0x0545: 'Y', 0x0547: '2',
  0x0549: '9', 0x054B: '9', 0x054C: 'N', 0x054E: 'V', 0x053D: 'X',
  0x053E: 'O', 0x053C: 'K',
};

bool _isStrippedRune(int r) =>
    r == 0x00AD ||
    r == 0x061C ||
    r == 0x180E ||
    r == 0xFEFF ||
    (r >= 0x0300 && r <= 0x036F) ||
    (r >= 0x0483 && r <= 0x0489) ||
    (r >= 0x0591 && r <= 0x05BD) ||
    (r >= 0x0610 && r <= 0x061A) ||
    (r >= 0x064B && r <= 0x065F) ||
    r == 0x0670 ||
    (r >= 0x06D6 && r <= 0x06DC) ||
    (r >= 0x0E31 && r <= 0x0E3A) ||
    (r >= 0x0E47 && r <= 0x0E4E) ||
    (r >= 0x1AB0 && r <= 0x1AFF) ||
    (r >= 0x1DC0 && r <= 0x1DFF) ||
    (r >= 0x200B && r <= 0x200F) ||
    (r >= 0x202A && r <= 0x202E) ||
    (r >= 0x2060 && r <= 0x2064) ||
    (r >= 0x2066 && r <= 0x206F) ||
    (r >= 0x20D0 && r <= 0x20FF) ||
    (r >= 0xFE00 && r <= 0xFE0F) ||
    (r >= 0xFE20 && r <= 0xFE2F) ||
    (r >= 0xE0100 && r <= 0xE01EF);

String _foldForScreen(String text) {
  final StringBuffer out = StringBuffer();
  for (final int r in text.runes) {
    if (_isStrippedRune(r)) continue;
    if (r >= 0xFF01 && r <= 0xFF5E) {
      out.writeCharCode(r - 0xFEE0);
    } else if (r == 0x3000) {
      out.write(' ');
    } else {
      out.write(_confusableFold[r] ?? String.fromCharCode(r));
    }
  }
  return out.toString();
}

String _decodeOnce(String text) {
  String s = text;
  s = s.replaceAllMapped(
    RegExp(r'%[uU]([0-9a-fA-F]{4})'),
    (Match m) => String.fromCharCode(int.parse(m.group(1)!, radix: 16)),
  );
  s = s.replaceAllMapped(
    RegExp(r'%(?:25)+([0-9a-fA-F]{2})'),
    (Match m) => String.fromCharCode(int.parse(m.group(1)!, radix: 16)),
  );
  s = s.replaceAllMapped(
    RegExp(r'%([0-9a-fA-F]{2})'),
    (Match m) => String.fromCharCode(int.parse(m.group(1)!, radix: 16)),
  );
  s = s.replaceAllMapped(
    RegExp(r'\\+[uU]\{([0-9a-fA-F]+)\}'),
    (Match m) {
      final int v = int.parse(m.group(1)!, radix: 16);
      return v <= 0x10FFFF ? String.fromCharCode(v) : m.group(0)!;
    },
  );
  s = s.replaceAllMapped(
    RegExp(r'\\+[uU]([0-9a-fA-F]{4})'),
    (Match m) => String.fromCharCode(int.parse(m.group(1)!, radix: 16)),
  );
  s = s.replaceAllMapped(
    RegExp(r'\\+[xX]([0-9a-fA-F]{2})'),
    (Match m) => String.fromCharCode(int.parse(m.group(1)!, radix: 16)),
  );
  s = s.replaceAllMapped(
    RegExp(r'&#[xX]([0-9a-fA-F]+);?'),
    (Match m) {
      final int v = int.parse(m.group(1)!, radix: 16);
      return v <= 0x10FFFF ? String.fromCharCode(v) : m.group(0)!;
    },
  );
  s = s.replaceAllMapped(
    RegExp(r'&#(\d+);?'),
    (Match m) {
      final int v = int.parse(m.group(1)!);
      return v <= 0x10FFFF ? String.fromCharCode(v) : m.group(0)!;
    },
  );
  return s.replaceAll('&amp;', '&');
}

String _normalizeForScreen(String text) {
  String s = _foldForScreen(text);
  for (int i = 0; i < 4; i++) {
    final String next = _foldForScreen(_decodeOnce(s));
    if (next == s) break;
    s = next.length > 1024 ? next.substring(0, 1024) : next;
  }
  return s;
}

/// M-b 扫描长度上限: 显示只截 64 字, 扫前 1024 字足够且防极端
/// 长文本二次扫描耗时; 原文与规范化形双查 (B3.3)。
bool _isSecretShaped(Object? value) {
  if (value == null) return false;
  String text = value.toString().trim();
  if (text.isEmpty) return false;
  if (text.length > 1024) text = text.substring(0, 1024);
  return _secretShaped.hasMatch(text) ||
      _secretShaped.hasMatch(_normalizeForScreen(text));
}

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
