import 'package:flutter/foundation.dart';

/// 吞异常统一日志: 原 catch(_) 静默处改记一笔, 故障可见可排障。
/// 只记上下文 + 异常类型 + 脱敏截断摘要, 不记密钥/令牌原文, 不落盘。
final List<String> swallowedErrorLog = <String>[];

/// 脱敏管线 (整类规则, 不逐变体打补丁):
/// 1. 多层反转义: 反斜杠串引号 / \uXXXX / HTML 实体 / 百分号分隔符,
///    循环到稳定, 双重/三重转义 JSON 先还原成普通形态。
/// 2. header 整值: 头名含 authorization/authentication/authenticate/
///    cookie 的类 (WWW-Authenticate, Proxy-Authorization, Set-Cookie
///    都在内), 分隔符冒号/等号/空格, 值不透明整段脱, 不枚举 scheme。
/// 3. 敏感键整值: 键名含敏感词干 (token/secret/password/pwd/sig/
///    assertion/credential/session/auth 等) 的类, 分隔符冒号/等号/
///    空格, 引号/list/object 整段, 等号裸值到结构分隔符,
///    冒号/空格裸值到行尾 (值可能多词)。
/// 4. 裸 scheme: Bearer/Basic/Digest/Negotiate/NTLM 等 + 后续整段。
/// 5. URL userinfo 整段。
/// 6. 兜底: PEM, 已知密钥前缀, JWT, 长不透明串。
/// 引号形态只脱值保留其余字段; 无引号 header 到行尾, 安全优先。
/// sig/otp/pin/pass/auth 等短词干用分词形态, 防 design/footprint/
/// shipping/author 误伤。

/// 强词干: 出现在键名任意位置即敏感。
const String _strongStems =
    r'(?:token|secret|password|passwd|passphrase|passcode|credential|'
    r'authorization|authentication|authenticate|cookie|session|assertion|'
    r'apikey|api-key|private|signature|csrf|xsrf|totp|bearer|oauth|jwt|'
    r'hmac|nonce|digest|pwd)';

/// 分词词干: 须为键名的独立段 (分隔符/驼峰/首尾), 防误伤普通词。
const String _segmentStems =
    r'(?:auth|sig|otp|pin|mfa|pass|response|code|state|key|cvv|'
    r'verification|signing)';

/// 敏感键名: 强词干任意位置, 或分词词干成段。
/// 键名只吃 [\w-] 且不跨引号/分隔符, 非敏感外层键不消费内层。
const String _sensitiveName =
    r'(?:[\w-]*' +
    _strongStems +
    r'[\w-]*|(?:[\w-]*[-_])?' +
    _segmentStems +
    r'(?:[-_][\w-]*)?)';

/// 驼峰分词键名 (大小写敏感单独跑, 防 (?=[A-Z]) 在不敏感模式误伤
/// design/signal 等普通词): sigValue, authCode, keyValue。
const String _camelName =
    r'[\w-]*(?:auth|sig|otp|pin|pass|code|key|Auth|Sig|Otp|Pin|Pass|Code|Key)'
    r'(?=[A-Z])[\w-]*';

/// header 名类: 值是强凭据, 整段不透明。
const String _opaqueName =
    r'[\w-]*(?:authorization|authentication|authenticate|cookie)[\w-]*';

/// 引号值 (双/单), 内部允许转义。
const String _quotedValue =
    r'''(?:\\?"(?:\\.|[^"\\])*\\?"|'[^']*')''';

String _unescapeLayers(String s) {
  String prev = '';
  int guard = 0;
  while (s != prev && guard++ < 4) {
    prev = s;
    // 零宽字符剥离 (防键名插零宽绕过)
    s = s.replaceAll(RegExp('[\u200b-\u200f\ufeff]'), '');
    // HTML 实体引号/分隔符 (&amp; 先还原一层, 循环剥嵌套)
    s = s
        .replaceAll('&amp;', '&')
        .replaceAll('&quot;', r'\"')
        .replaceAll('&#34;', r'\"')
        .replaceAll('&#x22;', r'\"')
        .replaceAll('&apos;', "'")
        .replaceAll('&#39;', "'");
    // \uXXXX 可打印 ASCII 还原 (含引号/冒号/等号)
    s = s.replaceAllMapped(RegExp(r'\\u00([2-7][0-9a-fA-F])'), (Match m) {
      final int code = int.parse(m.group(1)!, radix: 16);
      final String ch = String.fromCharCode(code);
      return ch == '"' ? r'\"' : ch;
    });
    // \xHH 十六进制转义 (可打印 ASCII)
    s = s.replaceAllMapped(RegExp(r'\\x([2-7][0-9a-fA-F])'), (Match m) {
      final String ch =
          String.fromCharCode(int.parse(m.group(1)!, radix: 16));
      return ch == '"' ? r'\"' : ch;
    });
    // 反斜杠串 + 引号: 双/三重转义剥到单层 \" 形态, 保留值内
    // 转义引号的边界 (不剥成裸引号, 防引号值提前闭合漏后段)。
    s = s.replaceAll(RegExp(r'''\\{2,}(?=")'''), r'\');
    s = s.replaceAll(RegExp(r"\\{2,}(?=')"), "'");
    // 转义分隔符 \: \= \& \; \,
    s = s.replaceAllMapped(
        RegExp(r'\\+([:=&;,])'), (Match m) => m.group(1)!);
    // 百分号编码的引号/分隔符
    s = s.replaceAllMapped(
        RegExp(r'%(22|27|3a|3d|26|3b)', caseSensitive: false), (Match m) {
      const Map<String, String> table = <String, String>{
        '22': r'\"',
        '27': "'",
        '3a': ':',
        '3d': '=',
        '26': '&',
        '3b': ';',
      };
      return table[m.group(1)!.toLowerCase()]!;
    });
  }
  return s;
}

String _redactSensitiveKeys(
    String input, String namePattern, bool caseSensitive) {
  String s = input;
  // 3. 敏感键整值, 引号/list/object 形态: 整段脱, 保留其余字段。
  // list/object 用贪婪到末尾闭合符, 第二项也在内。
  s = s.replaceAllMapped(
      RegExp(r'(\\?"?' +
          namePattern +
          r'\\?"?\s*[:=]\s*)(?:' +
          _quotedValue +
          r'|\[.*\]|\{.*\})',
          caseSensitive: caseSensitive),
      (Match m) => '${m.group(1)}<redacted>');
  s = s.replaceAllMapped(
      RegExp("('?" +
          namePattern +
          r"'?\s*[:=]\s*)(?:'[^']*'|\[.*\]|\{.*\})",
          caseSensitive: caseSensitive),
      (Match m) => '${m.group(1)}<redacted>');
  // 3. 敏感键整值, 等号裸值: 到结构分隔符 (& ; , 空白 } ] )。
  s = s.replaceAllMapped(
      RegExp(r'\b(' + namePattern + r''')(\\?["']?\s*=\s*)[^\s&,;}\])]+''',
          caseSensitive: caseSensitive),
      (Match m) => '${m.group(1)}${m.group(2)}<redacted>');
  // 3. 敏感键整值, 冒号/空格裸值: 值可能多词, 到行尾全脱。
  s = s.replaceAllMapped(
      RegExp(r'\b(' +
          namePattern +
          r''')(\\?["']?\s*(?::\s*|\s+))(?!"?<redacted>).*$''',
          caseSensitive: caseSensitive),
      (Match m) => '${m.group(1)}${m.group(2)}<redacted>');
  return s;
}

@visibleForTesting
String sanitizeLogText(Object e) {
  String s = e.toString().replaceAll(RegExp(r'\s+'), ' ');
  // 1. 多层反转义
  s = _unescapeLayers(s);
  // PEM 私钥: 头后整段脱。
  s = s.replaceAll(RegExp(r'-----BEGIN [A-Z ]*PRIVATE KEY-----.*'),
      '<redacted-private-key>');
  // 2. header 整值, 引号形态: 只脱值, 保留其余字段。
  s = s.replaceAllMapped(
      RegExp(r'(\\?"?' + _opaqueName + r'\\?"?\s*[:=]\s*)' + _quotedValue,
          caseSensitive: false),
      (Match m) => '${m.group(1)}<redacted>');
  // 2. header 整值, 无引号形态: 冒号/等号/空格分隔, 到行尾全脱。
  // 已脱引号形态不重复吃。
  s = s.replaceAllMapped(
      RegExp(r'\b(' + _opaqueName + r''')(\\?["']?\s*(?:[:=]\s*|\s+))(?!"?<redacted>).*$''',
          caseSensitive: false),
      (Match m) => '${m.group(1)}${m.group(2)}<redacted>');
  // 3. 敏感键整值 (不敏感词干 + 驼峰分词大小写敏感各一遍)
  s = _redactSensitiveKeys(s, _sensitiveName, false);
  s = _redactSensitiveKeys(s, _camelName, true);
  // 4. 裸 scheme: 后续整段脱 (Digest 参数, Negotiate/NTLM 令牌)。
  s = s.replaceAllMapped(
      RegExp(r'\b(Bearer|Basic|Token|Digest|Negotiate|NTLM|ApiKey)\s+.*$',
          caseSensitive: false),
      (Match m) => '${m.group(1)} <redacted>');
  // 5. URL userinfo: scheme://user:pass@host
  s = s.replaceAllMapped(RegExp(r'([a-zA-Z][a-zA-Z0-9+.-]*://)[^/@\s]+@'),
      (Match m) => '${m.group(1)}<redacted>@');
  // 6. 兜底: 已知密钥前缀长串
  s = s.replaceAll(
      RegExp(
          r'\b(?:ghp_|gho_|ghu_|ghs_|ghr_|github_pat_|glpat-|sk_live_|rk_live_|whsec_|sk-|sk-ant-|xox[baprs]-|xapp-|hf_|rc-|AIza|ya29\.|AKIA|ASIA)[A-Za-z0-9_\-.]{8,}'),
      '<redacted>');
  // 6. 兜底: JWT
  s = s.replaceAll(
      RegExp(r'\beyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+'),
      '<redacted>');
  // 6. 兜底: 长不透明串 (字母数字混合 >=32), 防无键名裸密钥。
  s = s.replaceAllMapped(RegExp(r'[A-Za-z0-9_\-+/=]{32,}'), (Match m) {
    final String v = m.group(0)!;
    final bool mixed =
        RegExp(r'[A-Za-z]').hasMatch(v) && RegExp(r'[0-9]').hasMatch(v);
    return mixed ? '<redacted>' : v;
  });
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
