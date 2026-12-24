import 'package:flutter/foundation.dart';

/// 吞异常统一日志: 原 catch(_) 静默处改记一笔, 故障可见可排障。
/// 只记上下文 + 异常类型 + 脱敏截断摘要, 不记密钥/令牌原文, 不落盘。
final List<String> swallowedErrorLog = <String>[];

/// 脱敏: 覆盖 key=value / JSON 冒号 / 引号变体, auth scheme,
/// URL userinfo 与 query token, 已知密钥前缀, JWT, PEM 私钥头。
@visibleForTesting
String sanitizeLogText(Object e) {
  String s = e.toString().replaceAll(RegExp(r'\s+'), ' ');
  // URL userinfo: scheme://user:pass@host
  s = s.replaceAllMapped(
      RegExp(r'([a-zA-Z][a-zA-Z0-9+.-]*://)[^/@\s]+@'),
      (Match m) => '${m.group(1)}<redacted>@');
  // auth scheme: Bearer/Basic/Token/Digest/ApiKey <value>
  s = s.replaceAllMapped(
      RegExp(r'\b(Bearer|Basic|Token|Digest|ApiKey)\s+[^\s,;]+',
          caseSensitive: false),
      (Match m) => '${m.group(1)} <redacted>');
  // key 分隔 value: 键名含敏感词 (含 hub_token/accessToken/X-Api-Key 等复合),
  // 分隔 = 或 :, 值双引号/单引号/裸值。
  s = s.replaceAllMapped(
    RegExp(
        r'''(["']?[\w-]*(?:token|key|secret|password|passwd|pwd|code|state|cookie|authorization|session|credential|auth)[\w-]*["']?\s*[:=]\s*)("[^"]*"|'[^']*'|[^\s&,;}\]]+)''',
        caseSensitive: false),
    (Match m) => '${m.group(1)}<redacted>',
  );
  // 已知密钥前缀长串
  s = s.replaceAll(
      RegExp(
          r'\b(?:ghp_|gho_|ghu_|ghs_|ghr_|github_pat_|glpat-|sk_live_|rk_live_|whsec_|sk-|sk-ant-|xox[baprs]-|xapp-|hf_|rc-|AIza|ya29\.|AKIA|ASIA)[A-Za-z0-9_\-.]{8,}'),
      '<redacted>');
  // JWT
  s = s.replaceAll(
      RegExp(r'\beyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+'),
      '<redacted>');
  // PEM 私钥头
  s = s.replaceAll(
      RegExp(r'-----BEGIN [A-Z ]*PRIVATE KEY-----.*'),
      '<redacted-private-key>');
  if (s.length > 160) s = '${s.substring(0, 160)}...';
  return s;
}

void logSwallowed(String context, Object e, [StackTrace? st]) {
  final String line =
      '[swallowed] $context ${e.runtimeType}: ${sanitizeLogText(e)}';
  swallowedErrorLog.add(line);
  if (swallowedErrorLog.length > 200) {
    swallowedErrorLog.removeRange(0, swallowedErrorLog.length - 200);
  }
  debugPrint(line);
}
