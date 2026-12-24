import 'package:flutter/foundation.dart';

/// 吞异常统一日志: 原 catch(_) 静默处改记一笔, 故障可见可排障。
/// 只记上下文 + 异常类型 + 脱敏截断摘要, 不记密钥/令牌原文, 不落盘。
final List<String> swallowedErrorLog = <String>[];

String _sanitize(Object e) {
  String s = e.toString().replaceAll(RegExp(r'\s+'), ' ');
  s = s.replaceAll(RegExp(r'(token|key|secret|password|code|state)=[^\s&,]+',
      caseSensitive: false), r'$1=<redacted>');
  s = s.replaceAll(RegExp(r'Bearer\s+\S+', caseSensitive: false),
      'Bearer <redacted>');
  if (s.length > 160) s = '${s.substring(0, 160)}...';
  return s;
}

void logSwallowed(String context, Object e, [StackTrace? st]) {
  final String line =
      '[swallowed] $context ${e.runtimeType}: ${_sanitize(e)}';
  swallowedErrorLog.add(line);
  if (swallowedErrorLog.length > 200) {
    swallowedErrorLog.removeRange(0, swallowedErrorLog.length - 200);
  }
  debugPrint(line);
}
