import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';

/// PostgreSQL / MongoDB 连接串探活 (手写协议, 无第三方驱动)。
///
/// 只做一件事: 拿连接串真连一次、真认证一次, 通了才算连上。
/// 不执行任何查询、不读任何数据。认证只支持 SCRAM-SHA-256
/// (PostgreSQL 另支持 MD5 与 TLS/本地明文), 不支持的认证方式
/// 如实报错, 不冒充连上。报错只带类别代码, 绝不带连接串、
/// 密码与服务器返回原文; 界面文案由调用方按代码翻译。

enum DataPayProbeError {
  /// 连接串格式不对 (缺主机/用户/端口越界等)。
  invalidFormat,

  /// mongodb+srv:// 需要 DNS SRV 查询, 本机探活暂不支持。
  srvUnsupported,

  /// 服务器拒绝认证 (密码错/用户不存在/数据库不存在)。
  authRejected,

  /// 服务器只提供不支持的认证方式 (如 SCRAM-SHA-1)。
  unsupportedAuth,

  /// 服务器要求明文密码但连接未加密且非本地, 拒绝发送。
  cleartextRefused,

  /// 服务器要求 MD5 密码响应但连接未加密且非本地, 拒绝发送
  /// (与明文同门, 文案区分, M7)。
  md5Refused,

  /// 要求 TLS 但服务器不支持 TLS。
  tlsUnsupported,

  /// 连不上 (DNS/拒绝连接/超时)。
  unreachable,

  /// 协议对不上或服务器返回了无法理解的响应。
  serverError,
}

class DataPayProbeException implements Exception {
  const DataPayProbeException(this.error);

  final DataPayProbeError error;

  @override
  String toString() => 'DataPayProbeException($error)';
}

Never _fail(DataPayProbeError error) => throw DataPayProbeException(error);

/// 规范化层统一入口 (PG/Mongo 共用, 不逐点打补丁):
/// 原始串里每个 % 后必须跟两位十六进制。截断 (%A / 末尾 %) 与
/// 非法 (%ZZ) 在 Uri 规范化后会被掩盖, 只能查原始串。
void _validatePercentEscapes(String raw) {
  for (int i = 0; i < raw.length; i++) {
    if (raw[i] == '%' &&
        (i + 2 >= raw.length ||
            int.tryParse(raw.substring(i + 1, i + 3), radix: 16) == null)) {
      _fail(DataPayProbeError.invalidFormat);
    }
  }
}

/// 严格百分号解码: 非法 UTF-8 (%FF) 抛 FormatException, 转义
/// 语法非法 (%A/%ZZ/末尾 %) 抛 ArgumentError, 两类统一收为
/// invalidFormat, 绝不逃逸到 UI。
String _decodeComponentStrict(String value) {
  try {
    return Uri.decodeComponent(value);
  } on FormatException {
    _fail(DataPayProbeError.invalidFormat);
  } on ArgumentError {
    _fail(DataPayProbeError.invalidFormat);
  }
}

/// 严格 query 解析 (PG/Mongo 共用): 保留重复键全集, 解码失败
/// 统一 invalidFormat。键按小写归一, 值原样保留。
Map<String, List<String>> _parseQueryStrict(String query) {
  final Map<String, List<String>> out = <String, List<String>>{};
  if (query.isEmpty) return out;
  for (final String pair in query.split('&')) {
    if (pair.isEmpty) continue;
    final int eq = pair.indexOf('=');
    final String rawKey = eq >= 0 ? pair.substring(0, eq) : pair;
    final String rawValue = eq >= 0 ? pair.substring(eq + 1) : '';
    String decode(String s) {
      try {
        return Uri.decodeQueryComponent(s);
      } on FormatException {
        _fail(DataPayProbeError.invalidFormat);
      } on ArgumentError {
        _fail(DataPayProbeError.invalidFormat);
      }
    }

    final String key = decode(rawKey).toLowerCase();
    out.putIfAbsent(key, () => <String>[]).add(decode(rawValue));
  }
  return out;
}

/// 取单值参数: 重复键值冲突 (大小写归一后) 拒绝, 不后值胜
/// (防 ?tls=true&tls=false 静默降级明文)。同值重复合法。
String? _singleQueryValue(Map<String, List<String>> query, String key) {
  final List<String>? values = query[key];
  if (values == null || values.isEmpty) return null;
  final String first = values.first;
  for (final String value in values.skip(1)) {
    if (value.toLowerCase() != first.toLowerCase()) {
      _fail(DataPayProbeError.invalidFormat);
    }
  }
  return first;
}

/// 解码后含 NUL 的凭据/库名拒绝: NUL 上线会被 C 字符串截断,
/// 可能把非空密码截成空 (Nexus 二读). 规范化层统一封。
void _rejectNul(String value) {
  if (value.contains('\x00')) _fail(DataPayProbeError.invalidFormat);
}

/// 严格端口 (PG/Mongo 共用): 只认十进制数字, 1..65535。
/// int.tryParse 与 Dart Uri 都接受 +号/空格/前导零, 显式 :0
/// 还会被 Uri.hasPort=false 静默吞成默认端口 (M9); 规范化层
/// 一律按原始串判: +27017/空格/空端口/0/65536/溢出拒绝,
/// 前导零 (027017) 是合法数字写法, 按数值接受不误拦。
int _parsePortStrict(String raw) {
  if (raw.isEmpty || raw.codeUnits.any((int c) => c < 0x30 || c > 0x39)) {
    _fail(DataPayProbeError.invalidFormat);
  }
  final String stripped = raw.replaceFirst(RegExp(r'^0+'), '');
  // 全零即显式 0 端口; 去前导零后超 5 位必溢出 65535。
  if (stripped.isEmpty || stripped.length > 5) {
    _fail(DataPayProbeError.invalidFormat);
  }
  final int port = int.parse(stripped);
  if (port > 65535) _fail(DataPayProbeError.invalidFormat);
  return port;
}

/// 严格 host (PG/Mongo 共用, M12): host 含 % 一律拒绝。
/// %00/%FF 字面 host 以前按字面接受报 unreachable 分类错误;
/// h%41x 还会被 Uri 解码成 hax 悄悄改主机。IPv6 zone id
/// ([fe80::1%25eth0]) 同含 %, 探活不支持, 同口径拒绝。
/// 空格/控制符/括号/逗号 (PG 多 host 串) 同样不是单 host。
void _validateHost(String host) {
  if (host.isEmpty ||
      host.contains('%') ||
      host.contains('[') ||
      host.contains(']') ||
      host.contains(',') ||
      host.codeUnits.any((int c) => c <= 0x20 || c == 0x7f)) {
    _fail(DataPayProbeError.invalidFormat);
  }
}

/// host[:port] 切分规范化层 (PG/Mongo 共用, B7):
/// 方括号形式按右括号位置取端口 ([::1]:27017 合法, 旧代码
/// startsWith(']:') 查整串开头把带端口 IPv6 100% 误拦);
/// 非方括号 host 含多冒号 (无括号 IPv6 ::1) 直接拒绝,
/// 不再 lastIndexOf 切成 host=':' port=1 畸形误收。
(String, int) _parseHostPort(String item, int defaultPort) {
  if (item.startsWith('[')) {
    final int close = item.indexOf(']');
    if (close < 0) _fail(DataPayProbeError.invalidFormat);
    final String host = item.substring(1, close);
    _validateHost(host);
    if (item.length == close + 1) return (host, defaultPort);
    if (item[close + 1] != ':') _fail(DataPayProbeError.invalidFormat);
    return (host, _parsePortStrict(item.substring(close + 2)));
  }
  final int colon = item.indexOf(':');
  if (colon < 0) {
    _validateHost(item);
    return (item, defaultPort);
  }
  final String host = item.substring(0, colon);
  final String portRaw = item.substring(colon + 1);
  if (portRaw.contains(':')) _fail(DataPayProbeError.invalidFormat);
  _validateHost(host);
  return (host, _parsePortStrict(portRaw));
}

/// SCRAM-SHA-256 客户端交换 (RFC 5802 / RFC 7677)。
/// PostgreSQL 的 client-first 里用户名为空 (用户名走 StartupMessage),
/// MongoDB 里带真实用户名, 由 [username] 决定。
class ScramSha256Exchange {
  ScramSha256Exchange({required this.username, String? clientNonce})
    : clientNonce = clientNonce ?? _randomNonce();

  final String username;
  final String clientNonce;

  String? _authMessage;
  List<int>? _saltedPassword;

  /// server-final 签名已验过 (会话级): 成功判定必须看它,
  /// 不能只看服务器自称 done / AuthenticationOk。
  bool serverFinalVerified = false;

  static String _randomNonce() {
    final Random random = Random.secure();
    final List<int> bytes = List<int>.generate(18, (_) => random.nextInt(256));
    return base64Encode(bytes);
  }

  static String _escapeUsername(String value) =>
      value.replaceAll('=', '=3D').replaceAll(',', '=2C');

  /// client-first-message-bare (不含 gs2 头 "n,,")。
  String get clientFirstBare => 'n=${_escapeUsername(username)},r=$clientNonce';

  /// 完整 client-first (带 gs2 头, 无 channel binding)。
  String get clientFirst => 'n,,$clientFirstBare';

  /// 收到 server-first 后算 client-final (含 proof)。
  /// 形状不对或服务器 nonce 不以客户端 nonce 开头时抛 serverError。
  String clientFinal(String serverFirst, String password) {
    final Map<String, String> attrs = <String, String>{};
    for (final String part in serverFirst.split(',')) {
      final int eq = part.indexOf('=');
      if (eq <= 0) _fail(DataPayProbeError.serverError);
      final String attrKey = part.substring(0, eq);
      if (attrs.containsKey(attrKey)) _fail(DataPayProbeError.serverError);
      attrs[attrKey] = part.substring(eq + 1);
    }
    // RFC 5802: m= 是强制扩展, 不认识就必须认证失败, 不能忽略。
    if (attrs.containsKey('m')) _fail(DataPayProbeError.serverError);
    final String? serverNonce = attrs['r'];
    final String? saltB64 = attrs['s'];
    final int? iterations = int.tryParse(attrs['i'] ?? '');
    if (serverNonce == null ||
        !serverNonce.startsWith(clientNonce) ||
        serverNonce.length == clientNonce.length ||
        saltB64 == null ||
        iterations == null ||
        iterations < 4096 ||
        iterations > 1000000) {
      _fail(DataPayProbeError.serverError);
    }
    final List<int> salt;
    try {
      salt = base64Decode(saltB64);
    } on FormatException {
      _fail(DataPayProbeError.serverError);
    }
    // 盐长下限 (M7): 空盐/短盐让离线破解变便宜, fail-closed。
    if (salt.length < 8) _fail(DataPayProbeError.serverError);
    final List<int> salted = pbkdf2HmacSha256(
      utf8.encode(password),
      salt,
      iterations,
    );
    _saltedPassword = salted;
    final String clientFinalWithoutProof =
        'c=${base64Encode(utf8.encode('n,,'))},r=$serverNonce';
    final String authMessage =
        '$clientFirstBare,$serverFirst,$clientFinalWithoutProof';
    _authMessage = authMessage;
    final List<int> clientKey = _hmac(salted, 'Client Key');
    final List<int> storedKey = sha256.convert(clientKey).bytes;
    final List<int> clientSignature = _hmac(storedKey, authMessage);
    final List<int> proof = List<int>.generate(
      clientKey.length,
      (int i) => clientKey[i] ^ clientSignature[i],
    );
    return '$clientFinalWithoutProof,p=${base64Encode(proof)}';
  }

  /// 校验 server-final 的 v= 签名; 不对抛 serverError。
  void verifyServerFinal(String serverFinal) {
    final String? authMessage = _authMessage;
    final List<int>? salted = _saltedPassword;
    if (authMessage == null || salted == null) {
      _fail(DataPayProbeError.serverError);
    }
    String? verifier;
    for (final String part in serverFinal.split(',')) {
      if (part.startsWith('v=')) verifier = part.substring(2);
      if (part.startsWith('e=')) _fail(DataPayProbeError.authRejected);
    }
    if (verifier == null) _fail(DataPayProbeError.serverError);
    final List<int> serverKey = _hmac(salted, 'Server Key');
    final String expected = base64Encode(_hmac(serverKey, authMessage));
    if (verifier != expected) _fail(DataPayProbeError.serverError);
    serverFinalVerified = true;
  }

  static List<int> _hmac(List<int> key, String message) =>
      Hmac(sha256, key).convert(utf8.encode(message)).bytes;
}

/// PBKDF2-HMAC-SHA256 (输出 32 字节, SCRAM 用)。
List<int> pbkdf2HmacSha256(List<int> password, List<int> salt, int iterations) {
  final Hmac hmac = Hmac(sha256, password);
  List<int> u = hmac.convert(<int>[...salt, 0, 0, 0, 1]).bytes;
  final List<int> out = List<int>.of(u);
  for (int i = 1; i < iterations; i++) {
    u = hmac.convert(u).bytes;
    for (int j = 0; j < out.length; j++) {
      out[j] ^= u[j];
    }
  }
  return out;
}

/// 带缓冲的 socket 读端: 按字节数精确读, 超时/断开统一报 unreachable。
class _BufferedSocket {
  _BufferedSocket(this._socket) {
    _listen();
  }

  Socket _socket;
  StreamSubscription<Uint8List>? _subscription;
  final List<int> _buffer = <int>[];
  Completer<void>? _waiter;
  bool _closed = false;

  void _listen() {
    _subscription = _socket.listen(
      (Uint8List data) {
        _buffer.addAll(data);
        _wake();
      },
      onError: (Object _) {
        _closed = true;
        _wake();
      },
      onDone: () {
        _closed = true;
        _wake();
      },
    );
  }

  void _wake() {
    final Completer<void>? waiter = _waiter;
    _waiter = null;
    waiter?.complete();
  }

  void write(List<int> bytes) => _socket.add(bytes);

  /// [deadline] 为整段交换的总截止 (B8): 与单次 15 秒截止取
  /// 更早者, 超总截止按 [timeoutError] 报 (流氓服务器拖住
  /// 认证循环属 serverError, 不是 unreachable)。
  Future<Uint8List> readExactly(
    int count, {
    DateTime? deadline,
    DataPayProbeError timeoutError = DataPayProbeError.unreachable,
  }) async {
    DateTime effective = DateTime.now().add(const Duration(seconds: 15));
    if (deadline != null && deadline.isBefore(effective)) {
      effective = deadline;
    }
    while (_buffer.length < count) {
      if (_closed) _fail(DataPayProbeError.unreachable);
      final Duration remaining = effective.difference(DateTime.now());
      if (remaining.isNegative) _fail(timeoutError);
      _waiter = Completer<void>();
      await _waiter!.future.timeout(
        remaining,
        onTimeout: () => _fail(timeoutError),
      );
    }
    final Uint8List out = Uint8List.fromList(_buffer.sublist(0, count));
    _buffer.removeRange(0, count);
    return out;
  }

  /// PostgreSQL SSL 升级: 取消当前订阅后把裸 socket 升为 TLS 再重听。
  /// 升级点缓冲必须为空 (服务器在 TLS 握手前不会再发数据)。
  Future<void> upgradeToTls(String host) async {
    if (_buffer.isNotEmpty) _fail(DataPayProbeError.serverError);
    await _subscription?.cancel();
    _subscription = null;
    try {
      _socket = await SecureSocket.secure(
        _socket,
        host: host,
      ).timeout(const Duration(seconds: 15));
    } catch (_) {
      _fail(DataPayProbeError.unreachable);
    }
    _closed = false;
    _listen();
  }

  void destroy() {
    unawaited(_subscription?.cancel());
    _socket.destroy();
  }
}

Future<_BufferedSocket> _connect(String host, int port, bool tls) async {
  try {
    final Socket socket = tls
        ? await SecureSocket.connect(
            host,
            port,
            timeout: const Duration(seconds: 10),
          )
        : await Socket.connect(
            host,
            port,
            timeout: const Duration(seconds: 10),
          );
    return _BufferedSocket(socket);
  } catch (_) {
    _fail(DataPayProbeError.unreachable);
  }
}

/// 只认回环 IP 字面 (127.0.0.0/8 与 ::1): localhost 是 DNS 名,
/// 可被解析到非回环地址, 不当本地放行明文/MD5/prefer 回退。
bool _isLocalHost(String host) {
  final String h = host.toLowerCase();
  if (h == '::1') return true;
  final List<String> parts = h.split('.');
  if (parts.length != 4 || parts.first != '127') return false;
  return parts.every((String part) {
    final int? value = int.tryParse(part);
    return value != null && value >= 0 && value <= 255;
  });
}

// ---------------------------------------------------------------------------
// PostgreSQL
// ---------------------------------------------------------------------------

class PostgresConnectionTarget {
  const PostgresConnectionTarget({
    required this.host,
    required this.port,
    required this.user,
    required this.password,
    required this.database,
    required this.sslMode,
  });

  final String host;
  final int port;
  final String user;
  final String password;
  final String database;

  /// disable / prefer / require (verify-ca、verify-full 按 require 处理,
  /// 且证书校验比 verify-ca 更严: 主机名也校验)。
  final String sslMode;

  /// 展示用标识 (不含密码)。
  String get label => '$user@$host:$port/$database';
}

/// 解析 postgresql:// 或 postgres:// 连接串; 形状不对抛 invalidFormat。
PostgresConnectionTarget parsePostgresConnectionString(String raw) {
  final String rawText = raw.trim();
  // 规范化层统一入口: 原始串百分号扫描 (B1'), 与 Mongo 同一函数。
  _validatePercentEscapes(rawText);
  final Uri? uri = Uri.tryParse(rawText);
  if (uri == null ||
      (uri.scheme != 'postgresql' && uri.scheme != 'postgres') ||
      uri.host.isEmpty) {
    _fail(DataPayProbeError.invalidFormat);
  }
  final List<String> userInfo = uri.userInfo.split(':');
  final String user = userInfo.isEmpty
      ? ''
      : _decodeComponentStrict(userInfo.first);
  final String password = userInfo.length < 2
      ? ''
      : _decodeComponentStrict(userInfo.sublist(1).join(':'));
  // host/port 按原始 authority 走规范化层 (B7/M9/M12): Uri 会
  // 把显式 :0 吞成默认端口、接受 +5432、把 h%41x 解码成 hax,
  // 只能查原始串。host 值仍用 uri.host (小写归一), 端口用
  // 严格解析结果。
  final int schemeEnd = rawText.indexOf('://');
  if (schemeEnd < 0) _fail(DataPayProbeError.invalidFormat);
  final String afterScheme = rawText.substring(schemeEnd + 3);
  int authorityEnd = afterScheme.length;
  for (final String sep in <String>['/', '?', '#']) {
    final int idx = afterScheme.indexOf(sep);
    if (idx >= 0 && idx < authorityEnd) authorityEnd = idx;
  }
  final String authority = afterScheme.substring(0, authorityEnd);
  final int atSign = authority.lastIndexOf('@');
  final String hostPort = atSign >= 0
      ? authority.substring(atSign + 1)
      : authority;
  final int port = _parseHostPort(hostPort, 5432).$2;
  String database = uri.path.startsWith('/')
      ? _decodeComponentStrict(uri.path.substring(1))
      : '';
  // query 走严格解析: 重复键冲突拒绝 (M5), 解码两类异常统一封。
  final Map<String, List<String>> query = _parseQueryStrict(uri.query);
  String sslMode = (_singleQueryValue(query, 'sslmode') ?? 'prefer')
      .toLowerCase();
  final String? sslFlag = _singleQueryValue(query, 'ssl')?.toLowerCase();
  // M6: ssl 与 sslmode 冲突拒绝, 与 Mongo tls/ssl 同口径。
  if (sslFlag == 'true' && sslMode == 'disable') {
    _fail(DataPayProbeError.invalidFormat);
  }
  if (sslFlag == 'false' &&
      (sslMode == 'require' ||
          sslMode == 'verify-ca' ||
          sslMode == 'verify-full')) {
    _fail(DataPayProbeError.invalidFormat);
  }
  if (sslFlag == 'true' && sslMode == 'prefer') sslMode = 'require';
  if (user.isEmpty) _fail(DataPayProbeError.invalidFormat);
  _rejectNul(user);
  _rejectNul(password);
  _rejectNul(database);
  if (port < 1 || port > 65535) _fail(DataPayProbeError.invalidFormat);
  if (database.isEmpty) database = user;
  if (sslMode == 'verify-ca' || sslMode == 'verify-full') {
    sslMode = 'require';
  }
  if (!<String>['disable', 'prefer', 'require'].contains(sslMode)) {
    _fail(DataPayProbeError.invalidFormat);
  }
  return PostgresConnectionTarget(
    host: uri.host,
    port: port,
    user: user,
    password: password,
    database: database,
    sslMode: sslMode,
  );
}

Uint8List _pgMessage(String type, List<int> body) {
  final BytesBuilder builder = BytesBuilder()
    ..addByte(type.codeUnitAt(0))
    ..add(_int32be(body.length + 4))
    ..add(body);
  return builder.toBytes();
}

List<int> _int32be(int value) =>
    (ByteData(4)..setInt32(0, value, Endian.big)).buffer.asUint8List();

int _readInt32be(List<int> bytes, int offset) => ByteData.sublistView(
  Uint8List.fromList(bytes),
  offset,
  offset + 4,
).getInt32(0, Endian.big);

/// 真连一次 PostgreSQL 并完成认证; 成功返回展示标识 (不含密码)。
Future<String> probePostgres(String connectionString) async {
  final PostgresConnectionTarget target = parsePostgresConnectionString(
    connectionString,
  );
  final _BufferedSocket conn = await _connect(target.host, target.port, false);
  bool tls = false;
  try {
    if (target.sslMode != 'disable') {
      // SSLRequest: 长度 8 + 魔数 80877103。
      conn.write(<int>[..._int32be(8), ..._int32be(80877103)]);
      final Uint8List reply = await conn.readExactly(1);
      if (reply[0] == 0x53) {
        // 'S'
        await conn.upgradeToTls(target.host);
        tls = true;
      } else if (target.sslMode == 'require' || !_isLocalHost(target.host)) {
        // prefer 非本地: TLS 被拒不静默回退明文 (中间人可伪造 'N');
        // 显式 sslmode=disable 才明文。本地回环 prefer 可回退。
        _fail(DataPayProbeError.tlsUnsupported);
      }
    }
    // StartupMessage: 协议 3.0 + user/database 参数。
    final BytesBuilder startup = BytesBuilder()
      ..add(_int32be(196608))
      ..add(utf8.encode('user'))
      ..addByte(0)
      ..add(utf8.encode(target.user))
      ..addByte(0)
      ..add(utf8.encode('database'))
      ..addByte(0)
      ..add(utf8.encode(target.database))
      ..addByte(0)
      ..addByte(0);
    final Uint8List startupBody = startup.toBytes();
    conn.write(<int>[..._int32be(startupBody.length + 4), ...startupBody]);

    final ScramSha256Exchange scram = ScramSha256Exchange(username: '');
    bool authenticated = false;
    // 真实凭据证明交换: SCRAM server-final 已验, 或明文/MD5
    // 密码已发送并被服务器接受。裸 AuthenticationOk (trust)
    // 不算验证通过。
    bool passwordSent = false;
    // B8: 认证循环双上限 (与 Mongo 轮次上限同类)。流氓服务器
    // 持续发 ParameterStatus/NoticeResponse 时, 单条长度校验
    // 挡不住无限 await: 消息数上限 64 (真 PG 认证期约 10-20
    // 条) + 总截止 45 秒 (慢滴漏也封顶), 超限 serverError。
    final DateTime authDeadline =
        DateTime.now().add(const Duration(seconds: 45));
    int messages = 0;
    while (true) {
      if (++messages > 64) _fail(DataPayProbeError.serverError);
      final Uint8List header = await conn.readExactly(
        5,
        deadline: authDeadline,
        timeoutError: DataPayProbeError.serverError,
      );
      final String type = String.fromCharCode(header[0]);
      final int length = _readInt32be(header, 1);
      if (length < 4 || length > 1048576) {
        _fail(DataPayProbeError.serverError);
      }
      final Uint8List body = await conn.readExactly(
        length - 4,
        deadline: authDeadline,
        timeoutError: DataPayProbeError.serverError,
      );
      switch (type) {
        case 'R': // Authentication
          final int kind = _readInt32be(body, 0);
          if (kind == 0) {
            if (!scram.serverFinalVerified && !passwordSent) {
              _fail(DataPayProbeError.serverError);
            }
            authenticated = true;
          } else if (kind == 3) {
            // 明文密码: 只在 TLS 或本地时发送。
            if (!tls && !_isLocalHost(target.host)) {
              _fail(DataPayProbeError.cleartextRefused);
            }
            conn.write(
              _pgMessage('p', <int>[...utf8.encode(target.password), 0]),
            );
            passwordSent = true;
          } else if (kind == 5) {
            // MD5 与明文同门: 响应可离线破解, 只在 TLS 或本地发送。
            if (!tls && !_isLocalHost(target.host)) {
              _fail(DataPayProbeError.md5Refused);
            }
            // MD5: md5(md5(password+user)+salt)
            final List<int> salt = body.sublist(4, 8);
            final String inner = md5
                .convert(utf8.encode('${target.password}${target.user}'))
                .toString();
            final String outer = md5.convert(<int>[
              ...utf8.encode(inner),
              ...salt,
            ]).toString();
            conn.write(_pgMessage('p', <int>[...utf8.encode('md5$outer'), 0]));
            passwordSent = true;
          } else if (kind == 10) {
            // SASL: 机制名列表, 只接受 SCRAM-SHA-256 (不含 -PLUS)。
            final List<String> mechanisms = utf8
                .decode(body.sublist(4), allowMalformed: true)
                .split('\x00')
                .where((String s) => s.isNotEmpty)
                .toList();
            if (!mechanisms.contains('SCRAM-SHA-256')) {
              _fail(DataPayProbeError.unsupportedAuth);
            }
            final List<int> first = utf8.encode(scram.clientFirst);
            conn.write(
              _pgMessage('p', <int>[
                ...utf8.encode('SCRAM-SHA-256'),
                0,
                ..._int32be(first.length),
                ...first,
              ]),
            );
          } else if (kind == 11) {
            // SASLContinue: server-first。
            final String serverFirst = utf8.decode(body.sublist(4));
            final String clientFinal = scram.clientFinal(
              serverFirst,
              target.password,
            );
            conn.write(_pgMessage('p', utf8.encode(clientFinal)));
          } else if (kind == 12) {
            // SASLFinal: 校验服务器签名。
            scram.verifyServerFinal(utf8.decode(body.sublist(4)));
          } else {
            _fail(DataPayProbeError.unsupportedAuth);
          }
        case 'E': // ErrorResponse: 只看 SQLSTATE 类别, 不透传原文。
          String? sqlState;
          int offset = 0;
          while (offset < body.length && body[offset] != 0) {
            final int field = body[offset];
            final int end = body.indexOf(0, offset + 1);
            if (end < 0) break;
            if (field == 0x43) {
              // 'C'
              sqlState = utf8.decode(body.sublist(offset + 1, end));
            }
            offset = end + 1;
          }
          if (sqlState != null &&
              (sqlState.startsWith('28') || sqlState == '3D000')) {
            _fail(DataPayProbeError.authRejected);
          }
          _fail(DataPayProbeError.serverError);
        case 'Z': // ReadyForQuery
          if (!authenticated) _fail(DataPayProbeError.serverError);
          conn.write(_pgMessage('X', const <int>[]));
          return target.label;
        default:
          // ParameterStatus / BackendKeyData / NoticeResponse 等忽略。
          break;
      }
    }
  } on DataPayProbeException {
    rethrow;
  } catch (_) {
    _fail(DataPayProbeError.serverError);
  } finally {
    conn.destroy();
  }
}

// ---------------------------------------------------------------------------
// MongoDB (OP_MSG + SCRAM-SHA-256, 最小 BSON)
// ---------------------------------------------------------------------------

class MongoConnectionTarget {
  const MongoConnectionTarget({
    required this.hosts,
    required this.user,
    required this.password,
    required this.database,
    required this.authSource,
    required this.useTls,
  });

  /// (host, port) 列表, 按序尝试连接。
  final List<(String, int)> hosts;
  final String user;
  final String password;
  final String database;
  final String authSource;
  final bool useTls;

  String get label {
    final (String host, int port) = hosts.first;
    final String db = database.isEmpty ? authSource : database;
    if (user.isEmpty) {
      // 未认证连通与已认证保存必须可区分 (M1)。
      return '$host:$port/$db (unauthenticated)';
    }
    return '$user@$host:$port/$db';
  }
}

/// 解析 mongodb:// 连接串; mongodb+srv:// 如实报 srvUnsupported
/// (需要 DNS SRV 查询, Dart 标准库没有)。
MongoConnectionTarget parseMongoConnectionString(String raw) {
  final String text = raw.trim();
  if (text.toLowerCase().startsWith('mongodb+srv://')) {
    _fail(DataPayProbeError.srvUnsupported);
  }
  if (!text.toLowerCase().startsWith('mongodb://')) {
    _fail(DataPayProbeError.invalidFormat);
  }
  // 规范化层统一入口: 原始串百分号扫描 (B1'), 与 PG 同一函数。
  _validatePercentEscapes(text);
  // 多 host 串 Uri 解析不了 authority, 全程手工切:
  // mongodb://[user:pass@]host1[:port][,host2...][/db][?query]
  final String rest = text.substring('mongodb://'.length);
  int authorityEnd = rest.length;
  for (final String sep in <String>['/', '?']) {
    final int idx = rest.indexOf(sep);
    if (idx >= 0 && idx < authorityEnd) authorityEnd = idx;
  }
  String authority = rest.substring(0, authorityEnd);
  final String tail = rest.substring(authorityEnd);
  String user = '';
  String password = '';
  final int at = authority.lastIndexOf('@');
  if (at >= 0) {
    final String userInfo = authority.substring(0, at);
    authority = authority.substring(at + 1);
    final int colon = userInfo.indexOf(':');
    user = _decodeComponentStrict(
      colon >= 0 ? userInfo.substring(0, colon) : userInfo,
    );
    password = colon >= 0
        ? _decodeComponentStrict(userInfo.substring(colon + 1))
        : '';
  }
  final List<(String, int)> hosts = <(String, int)>[];
  for (final String part in authority.split(',')) {
    final String item = part.trim();
    // 空 host 项 (h1,,h2 / 尾逗号) 是畸形串, 不静默跳过。
    if (item.isEmpty) _fail(DataPayProbeError.invalidFormat);
    // B7: 方括号 IPv6 带/无端口、无括号多冒号、host 含 %、
    // 端口 0/+号/溢出全走规范化层, 与 PG 同一函数。
    hosts.add(_parseHostPort(item, 27017));
  }
  if (hosts.isEmpty) _fail(DataPayProbeError.invalidFormat);
  _rejectNul(user);
  _rejectNul(password);
  // M8: 空用户带密码无法认证, 不按未认证静默保存。
  if (user.isEmpty && password.isNotEmpty) {
    _fail(DataPayProbeError.invalidFormat);
  }
  String database = '';
  final int q = tail.indexOf('?');
  final String path = q >= 0 ? tail.substring(0, q) : tail;
  if (path.startsWith('/') && path.length > 1) {
    database = _decodeComponentStrict(path.substring(1));
  }
  // query 走严格解析: 重复键冲突拒绝 (M5), 解码两类异常统一封 (B1')。
  final Map<String, List<String>> query = q >= 0
      ? _parseQueryStrict(tail.substring(q + 1))
      : <String, List<String>>{};
  final String authSource =
      _singleQueryValue(query, 'authsource') ??
      (database.isNotEmpty ? database : 'admin');
  // M10: database/authSource 与 user/password 同一 NUL 检查
  // (authSource=a%00b 以前漏拒); 显式空 authSource 同样拒绝,
  // 不拿空 $db 去撞服务器。
  _rejectNul(database);
  _rejectNul(authSource);
  if (authSource.isEmpty) _fail(DataPayProbeError.invalidFormat);
  // M13: 未知 query 选项 (replicaSet/retryWrites/tlsInsecure
  // 等) 静默忽略, 只认 tls/ssl/authSource。忽略方向更严:
  // tlsInsecure 被忽略意味着证书校验照常开, 不会降级;
  // directConnection 等不影响探活结论。文案如实标注只认
  // tls 与 authSource (见连接器 keyHelp)。
  // tls/ssl 键值大小写不敏感, 只认 true/false; 不认识的值
  // (1/yes 等) 报 invalidFormat, 绝不静默明文 (fail-open)。
  bool? parseTlsFlag(String key) {
    final String? raw = _singleQueryValue(query, key);
    if (raw == null) return null;
    final String value = raw.toLowerCase();
    if (value == 'true') return true;
    if (value == 'false') return false;
    _fail(DataPayProbeError.invalidFormat);
  }

  final bool? tlsFlag = parseTlsFlag('tls');
  final bool? sslFlag = parseTlsFlag('ssl');
  if (tlsFlag != null && sslFlag != null && tlsFlag != sslFlag) {
    _fail(DataPayProbeError.invalidFormat);
  }
  final bool useTls = tlsFlag ?? sslFlag ?? false;
  return MongoConnectionTarget(
    hosts: hosts,
    user: user,
    password: password,
    database: database,
    authSource: authSource,
    useTls: useTls,
  );
}

/// 最小 BSON 编码: int32 / string / binary / 子文档 / bool。
Uint8List encodeBsonDocument(Map<String, Object?> doc) {
  final BytesBuilder body = BytesBuilder();
  doc.forEach((String key, Object? value) {
    final List<int> keyBytes = <int>[...utf8.encode(key), 0];
    if (value is int) {
      body
        ..addByte(0x10)
        ..add(keyBytes)
        ..add(
          (ByteData(4)..setInt32(0, value, Endian.little)).buffer.asUint8List(),
        );
    } else if (value is String) {
      final List<int> text = utf8.encode(value);
      body
        ..addByte(0x02)
        ..add(keyBytes)
        ..add(
          (ByteData(
            4,
          )..setInt32(0, text.length + 1, Endian.little)).buffer.asUint8List(),
        )
        ..add(text)
        ..addByte(0);
    } else if (value is List<int>) {
      body
        ..addByte(0x05)
        ..add(keyBytes)
        ..add(
          (ByteData(
            4,
          )..setInt32(0, value.length, Endian.little)).buffer.asUint8List(),
        )
        ..addByte(0)
        ..add(value);
    } else if (value is Map<String, Object?>) {
      body
        ..addByte(0x03)
        ..add(keyBytes)
        ..add(encodeBsonDocument(value));
    } else if (value is bool) {
      body
        ..addByte(0x08)
        ..add(keyBytes)
        ..addByte(value ? 1 : 0);
    } else {
      _fail(DataPayProbeError.serverError);
    }
  });
  final Uint8List bodyBytes = body.toBytes();
  final BytesBuilder out = BytesBuilder()
    ..add(
      (ByteData(
        4,
      )..setInt32(0, bodyBytes.length + 5, Endian.little)).buffer.asUint8List(),
    )
    ..add(bodyBytes)
    ..addByte(0);
  return out.toBytes();
}

/// 最小 BSON 解码: 探活响应里出现的类型都覆盖, 不认识的类型报
/// serverError 而不是猜。
Map<String, Object?> decodeBsonDocument(Uint8List bytes) {
  int offset = 0;
  int readInt32() {
    final int value = ByteData.sublistView(
      bytes,
      offset,
      offset + 4,
    ).getInt32(0, Endian.little);
    offset += 4;
    return value;
  }

  // M11: 嵌套深度上限 100 (与 MongoDB 本身一致), 流氓响应
  // 嵌套 20000 层以前抛 StackOverflowError 逃逸解码器。
  Map<String, Object?> readDocument(int depth) {
    if (depth > 100) _fail(DataPayProbeError.serverError);
    final int start = offset;
    final int length = readInt32();
    if (length < 5 || start + length > bytes.length) {
      _fail(DataPayProbeError.serverError);
    }
    final Map<String, Object?> doc = <String, Object?>{};
    while (true) {
      final int type = bytes[offset++];
      if (type == 0) break;
      final int keyEnd = bytes.indexOf(0, offset);
      if (keyEnd < 0) _fail(DataPayProbeError.serverError);
      final String key = utf8.decode(bytes.sublist(offset, keyEnd));
      offset = keyEnd + 1;
      switch (type) {
        case 0x01: // double
          doc[key] = ByteData.sublistView(
            bytes,
            offset,
            offset + 8,
          ).getFloat64(0, Endian.little);
          offset += 8;
        case 0x02: // string
          final int len = readInt32();
          doc[key] = utf8.decode(bytes.sublist(offset, offset + len - 1));
          offset += len;
        case 0x03: // embedded document
          doc[key] = readDocument(depth + 1);
        case 0x04: // array (当作下标文档读)
          doc[key] = readDocument(depth + 1);
        case 0x05: // binary
          final int len = readInt32();
          final int subtype = bytes[offset++];
          if (subtype == 2) {
            // 旧式 binary: 内层还有一个长度。
            final int inner = readInt32();
            doc[key] = bytes.sublist(offset, offset + inner);
            offset += inner;
          } else {
            doc[key] = bytes.sublist(offset, offset + len);
            offset += len;
          }
        case 0x07: // ObjectId
          doc[key] = bytes.sublist(offset, offset + 12);
          offset += 12;
        case 0x08: // bool
          doc[key] = bytes[offset++] != 0;
        case 0x09: // UTC datetime
        case 0x11: // timestamp
        case 0x12: // int64
          doc[key] = ByteData.sublistView(
            bytes,
            offset,
            offset + 8,
          ).getInt64(0, Endian.little);
          offset += 8;
        case 0x0A: // null
          doc[key] = null;
        case 0x10: // int32
          doc[key] = readInt32();
        default:
          _fail(DataPayProbeError.serverError);
      }
    }
    if (offset != start + length) _fail(DataPayProbeError.serverError);
    return doc;
  }

  final Map<String, Object?> doc = readDocument(1);
  if (offset != bytes.length) _fail(DataPayProbeError.serverError);
  return doc;
}

int _mongoRequestId = 1;

Future<Map<String, Object?>> _mongoCommand(
  _BufferedSocket conn,
  Map<String, Object?> command,
) async {
  final Uint8List doc = encodeBsonDocument(command);
  final int requestId = _mongoRequestId++;
  final BytesBuilder out = BytesBuilder()
    ..add(
      (ByteData(4)..setInt32(0, 16 + 4 + 1 + doc.length, Endian.little)).buffer
          .asUint8List(),
    )
    ..add(
      (ByteData(4)..setInt32(0, requestId, Endian.little)).buffer.asUint8List(),
    )
    ..add((ByteData(4)..setInt32(0, 0, Endian.little)).buffer.asUint8List())
    ..add((ByteData(4)..setInt32(0, 2013, Endian.little)).buffer.asUint8List())
    ..add((ByteData(4)..setInt32(0, 0, Endian.little)).buffer.asUint8List())
    ..addByte(0)
    ..add(doc);
  conn.write(out.toBytes());

  final Uint8List header = await conn.readExactly(16);
  final int length = ByteData.sublistView(
    header,
    0,
    4,
  ).getInt32(0, Endian.little);
  final int opCode = ByteData.sublistView(
    header,
    12,
    16,
  ).getInt32(0, Endian.little);
  if (opCode != 2013 || length < 21 || length > 16777216) {
    _fail(DataPayProbeError.serverError);
  }
  final Uint8List rest = await conn.readExactly(length - 16);
  int offset = 4; // flagBits
  Map<String, Object?>? result;
  while (offset < rest.length) {
    final int kind = rest[offset++];
    // 长度字段本身必须完整在界内, 否则 serverError 不越界读。
    if (rest.length - offset < 4) _fail(DataPayProbeError.serverError);
    final int sectionLength = ByteData.sublistView(
      rest,
      offset,
      offset + 4,
    ).getInt32(0, Endian.little);
    if (kind == 0) {
      // BSON 文档长 >=5 且不越界 (与 kind=1 同一长度校验口径)。
      if (sectionLength < 5 || offset + sectionLength > rest.length) {
        _fail(DataPayProbeError.serverError);
      }
      result = decodeBsonDocument(
        Uint8List.sublistView(rest, offset, offset + sectionLength),
      );
      offset += sectionLength;
    } else if (kind == 1) {
      // B5: sectionLength 含自身 4 字节, 必须 >=4 且不越界;
      // -1/0/小值会让 offset 不前进或回退, 同步死循环挂死 UI。
      if (sectionLength < 4 || offset + sectionLength > rest.length) {
        _fail(DataPayProbeError.serverError);
      }
      offset += sectionLength;
    } else {
      _fail(DataPayProbeError.serverError);
    }
  }
  if (result == null) _fail(DataPayProbeError.serverError);
  return result;
}

void _mongoCheckOk(Map<String, Object?> response) {
  final Object? ok = response['ok'];
  if (ok == 1 || ok == 1.0) return;
  final Object? code = response['code'];
  if (code == 18) _fail(DataPayProbeError.authRejected);
  _fail(DataPayProbeError.serverError);
}

/// 真连一次 MongoDB: hello 探活 + (有用户名时) SCRAM-SHA-256 认证。
/// 成功返回展示标识 (不含密码)。
Future<String> probeMongo(String connectionString) async {
  final MongoConnectionTarget target = parseMongoConnectionString(
    connectionString,
  );
  _BufferedSocket? conn;
  for (final (String host, int port) in target.hosts) {
    try {
      conn = await _connect(host, port, target.useTls);
      break;
    } on DataPayProbeException {
      conn = null;
    }
  }
  if (conn == null) _fail(DataPayProbeError.unreachable);
  try {
    final Map<String, Object?> hello = await _mongoCommand(
      conn,
      <String, Object?>{'hello': 1, '\$db': 'admin'},
    );
    _mongoCheckOk(hello);
    if (target.user.isEmpty) return target.label;

    final ScramSha256Exchange scram = ScramSha256Exchange(
      username: target.user,
    );
    Map<String, Object?> response = await _mongoCommand(conn, <String, Object?>{
      'saslStart': 1,
      'mechanism': 'SCRAM-SHA-256',
      'payload': utf8.encode(scram.clientFirst),
      'options': <String, Object?>{'skipEmptyExchange': true},
      '\$db': target.authSource,
    });
    _mongoCheckOk(response);
    bool sentClientFinal = false;
    int rounds = 0;
    while (response['done'] != true) {
      if (++rounds > 5) _fail(DataPayProbeError.serverError);
      final Object? conversationId = response['conversationId'];
      final Object? payload = response['payload'];
      if (conversationId is! int || payload is! List<int>) {
        _fail(DataPayProbeError.serverError);
      }
      final String serverMessage = utf8.decode(payload);
      final List<int> replyPayload;
      if (!sentClientFinal) {
        replyPayload = utf8.encode(
          scram.clientFinal(serverMessage, target.password),
        );
        sentClientFinal = true;
      } else {
        // 服务器没走 skipEmptyExchange: 先验 server-final 再发空包收尾。
        scram.verifyServerFinal(serverMessage);
        replyPayload = const <int>[];
      }
      response = await _mongoCommand(conn, <String, Object?>{
        'saslContinue': 1,
        'conversationId': conversationId,
        'payload': replyPayload,
        '\$db': target.authSource,
      });
      _mongoCheckOk(response);
      if (response['done'] == true && sentClientFinal) {
        final Object? finalPayload = response['payload'];
        if (finalPayload is List<int> && finalPayload.isNotEmpty) {
          scram.verifyServerFinal(utf8.decode(finalPayload));
        }
      }
    }
    // done=true 不等于认证通过: 必须发过 client-final 且
    // server-final 签名已验 (空 final payload 仅在上一轮
    // saslContinue 已验签名时合法)。
    if (!sentClientFinal || !scram.serverFinalVerified) {
      _fail(DataPayProbeError.serverError);
    }
    return target.label;
  } on DataPayProbeException {
    rethrow;
  } catch (_) {
    _fail(DataPayProbeError.serverError);
  } finally {
    conn.destroy();
  }
}
