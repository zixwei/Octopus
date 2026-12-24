import 'package:flutter/foundation.dart';

/// 吞异常统一日志: 原 catch(_) 静默处改记一笔, 故障可见可排障。
/// 只记上下文 + 异常类型 + 脱敏截断摘要, 不记密钥/令牌原文, 不落盘。
final List<String> swallowedErrorLog = <String>[];

/// 整 header 不透明的头名: 值是强凭据, 不枚举 scheme/参数/键值对。
const String _opaqueHeaders =
    r'(?:Proxy-Authorization|Set-Cookie2?|Cookie2?|Authorization|Authentication)';

/// 脱敏: 整 header 不透明先脱, 再敏感键值 (含转义 JSON 与 list/object
/// 整段), auth scheme, URL userinfo 与 query, 已知密钥前缀, JWT, PEM。
@visibleForTesting
String sanitizeLogText(Object e) {
  String s = e.toString().replaceAll(RegExp(r'\s+'), ' ');
  // PEM 私钥: 头后整段脱。
  s = s.replaceAll(
      RegExp(r'-----BEGIN [A-Z ]*PRIVATE KEY-----.*'),
      '<redacted-private-key>');
  // URL userinfo: scheme://user:pass@host
  s = s.replaceAllMapped(
      RegExp(r'([a-zA-Z][a-zA-Z0-9+.-]*://)[^/@\s]+@'),
      (Match m) => '${m.group(1)}<redacted>@');
  // 整 header 不透明, 引号形态 (JSON/转义 JSON): 值整段脱, 保留其余字段。
  s = s.replaceAllMapped(
      RegExp(r'(\\"' + _opaqueHeaders + r'\\"\s*[:=]\s*\\")(?:\\.|[^"\\])*(\\")',
          caseSensitive: false),
      (Match m) => '${m.group(1)}<redacted>${m.group(2)}');
  s = s.replaceAllMapped(
      RegExp(r'("' + _opaqueHeaders + r'"\s*[:=]\s*")(?:\\.|[^"\\])*(")',
          caseSensitive: false),
      (Match m) => '${m.group(1)}<redacted>${m.group(2)}');
  s = s.replaceAllMapped(
      RegExp(r"('" + _opaqueHeaders + r"'\s*[:=]\s*')[^']*(')",
          caseSensitive: false),
      (Match m) => '${m.group(1)}<redacted>${m.group(2)}');
  // 整 header 不透明, 无引号形态: 头名后整段到行尾全脱。任何 scheme
  // (Negotiate 等), Digest 参数, AWS Signature, Cookie 后对都在内。
  // 已脱的引号形态不重复吃。
  s = s.replaceAllMapped(
      RegExp(
          r'\b(' + _opaqueHeaders + r''')(\\?["']?\s*[:=]\s*)(?!["']?<redacted>).*$''',
          caseSensitive: false),
      (Match m) => '${m.group(1)}${m.group(2)}<redacted>');
  // 裸 Digest 参数形态: Digest k=v, ... 整段脱 (response 在内)。
  s = s.replaceAll(
      RegExp(r'\bDigest\s+[\w-]+\s*=.*$', caseSensitive: false),
      'Digest <redacted>');
  // auth scheme: Bearer/Basic/Token/Digest/ApiKey <value>
  s = s.replaceAllMapped(
      RegExp(r'\b(Bearer|Basic|Token|Digest|ApiKey)\s+[^\s,;]+',
          caseSensitive: false),
      (Match m) => '${m.group(1)} <redacted>');
  // 敏感键值: 只匹配敏感键名本身 (非敏感键不消费, 防 error:token= /
  // data:{...token...} 被外层吞掉漏检), 键名可带反斜杠引号 (转义 JSON),
  // 分隔 = 或 :, 值转义引号串/引号串/单引号串/list 整段/object 整段/裸值。
  // otp/signing/pin/mfa/response/pass 用分词形态, 防 footprint/design 误伤。
  s = s.replaceAllMapped(
    RegExp(
        r'''(\\?["']?)([\w-]*(?:token|secret|password|passwd|passphrase|passcode|credential|authorization|authentication|cookie|session|apikey|api-key|private|signature|csrf|xsrf|totp|bearer|auth|code|state|key|cvv|verification)[\w-]*|(?:[\w-]*[-_])?(?:otp|signing|pin|mfa|response|pass)(?:[-_][\w-]*)?)(\\?["']?)(\s*[:=]\s*)(\\"(?:\\.|[^"\\])*\\"|"(?:\\.|[^"\\])*"|'[^']*'|\[.*\]|\{.*\}|[^\s&,;}\]]+)''',
        caseSensitive: false),
    (Match m) =>
        '${m.group(1)}${m.group(2)}${m.group(3)}${m.group(4)}<redacted>',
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
