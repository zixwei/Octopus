import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'config.dart';

/// 第三方连接器 (GitHub / Crosswalk / Google Workspace 等)。
///
/// 安全边界 (硬规矩):
/// - 密钥只存本机安全存储 (flutter_secure_storage, Windows 上走
///   DPAPI), 绝不发给 Hub、绝不进日志/报错文案、绝不回显明文。
/// - 连接 = 先拿密钥向对方官方接口验一次 (whoami), 验通才落盘;
///   验不通不保存, 报错只说原因类别, 不带密钥与响应原文。
/// - 断开 = 删掉本地密钥与连接记录, 不留残留。
/// - 还没做通的厂商明确标"即将支持", 不造假连接状态。

enum ThirdPartyAuthKind {
  /// 填密钥/令牌即可真连 (已实现校验)。
  apiKey,

  /// 入口先占位, 还不能连。
  comingSoon,
}

class ThirdPartyConnectorDef {
  const ThirdPartyConnectorDef({
    required this.id,
    required this.name,
    required this.description,
    required this.authKind,
    this.keyHint = '',
    this.keyHelp = '',
  });

  final String id;
  final String name;
  final String description;
  final ThirdPartyAuthKind authKind;

  /// 密钥输入框提示 (如去哪里拿密钥), 不含任何真实密钥。
  final String keyHint;
  final String keyHelp;

  bool get canConnect => authKind == ThirdPartyAuthKind.apiKey;
}

/// 可添加的第三方连接目录。顺序即页面展示顺序。
const List<ThirdPartyConnectorDef> thirdPartyConnectorCatalog =
    <ThirdPartyConnectorDef>[
      ThirdPartyConnectorDef(
        id: 'github',
        name: 'GitHub',
        description: '仓库、Issue 与 PR',
        authKind: ThirdPartyAuthKind.apiKey,
        keyHint: 'Personal Access Token',
        keyHelp:
            '在 GitHub 设置里生成 Personal Access Token 后粘贴到这里。'
            '令牌只存在这台电脑的安全存储里, 不会发给 Hub。',
      ),
      ThirdPartyConnectorDef(
        id: 'crosswalk',
        name: 'Crosswalk',
        description: '消息板、任务与共享文件',
        authKind: ThirdPartyAuthKind.apiKey,
        keyHint: 'Crosswalk API 密钥',
        keyHelp:
            '在 Crosswalk 的密钥页生成 API 密钥后粘贴到这里。'
            '密钥只存在这台电脑的安全存储里, 不会发给 Hub。',
      ),
      ThirdPartyConnectorDef(
        id: 'google-workspace',
        name: 'Google Workspace',
        description: 'Gmail、Calendar 与 Drive',
        authKind: ThirdPartyAuthKind.comingSoon,
      ),
      ThirdPartyConnectorDef(
        id: 'notion',
        name: 'Notion',
        description: '页面与数据库',
        authKind: ThirdPartyAuthKind.comingSoon,
      ),
      ThirdPartyConnectorDef(
        id: 'slack',
        name: 'Slack',
        description: '频道消息',
        authKind: ThirdPartyAuthKind.comingSoon,
      ),
    ];

ThirdPartyConnectorDef? thirdPartyDefById(String id) {
  for (final ThirdPartyConnectorDef def in thirdPartyConnectorCatalog) {
    if (def.id == id) return def;
  }
  return null;
}

/// 一条第三方连接的可见状态。绝不携带密钥本身。
class ThirdPartyConnection {
  const ThirdPartyConnection({
    required this.def,
    required this.connected,
    this.accountLabel,
    this.connectedAt,
  });

  final ThirdPartyConnectorDef def;
  final bool connected;

  /// 校验时对方返回的账号标识 (GitHub 登录名 / Crosswalk 账号名),
  /// 只用于展示"连的是谁", 不是密钥。
  final String? accountLabel;
  final DateTime? connectedAt;

  bool get comingSoon => !def.canConnect;
}

/// 连接失败 (文案可直接给用户看, 不含密钥与响应原文)。
class ThirdPartyConnectException implements Exception {
  const ThirdPartyConnectException(this.message);

  final String message;

  @override
  String toString() => message;
}

/// 密钥存储抽象: 生产走 flutter_secure_storage, 测试用内存实现。
abstract class SecretStore {
  Future<String?> read(String key);
  Future<void> write(String key, String value);
  Future<void> delete(String key);
}

class FlutterSecureSecretStore implements SecretStore {
  FlutterSecureSecretStore([FlutterSecureStorage? storage])
    : _storage = storage ?? const FlutterSecureStorage();

  final FlutterSecureStorage _storage;

  @override
  Future<String?> read(String key) => _storage.read(key: key);

  @override
  Future<void> write(String key, String value) =>
      _storage.write(key: key, value: value);

  @override
  Future<void> delete(String key) => _storage.delete(key: key);
}

/// 拿密钥向对方验一次, 返回账号标识 (可为空); 失败抛
/// [ThirdPartyConnectException]。
typedef ThirdPartyVerifier = Future<String?> Function(
  ThirdPartyConnectorDef def,
  String key,
);

class ThirdPartyConnectorStore {
  ThirdPartyConnectorStore({SecretStore? secrets, ThirdPartyVerifier? verifier})
    : _secrets = secrets ?? FlutterSecureSecretStore(),
      _verifier = verifier ?? verifyThirdPartyKey;

  final SecretStore _secrets;
  final ThirdPartyVerifier _verifier;

  static String _keyKey(String id) => 'third_party_connector.$id.key';
  static String _labelKey(String id) => 'third_party_connector.$id.label';
  static String _atKey(String id) => 'third_party_connector.$id.connected_at';

  /// 目录里每家的当前状态 (即将支持的永远未连接)。
  Future<List<ThirdPartyConnection>> listConnections() async {
    final List<ThirdPartyConnection> out = <ThirdPartyConnection>[];
    for (final ThirdPartyConnectorDef def in thirdPartyConnectorCatalog) {
      if (!def.canConnect) {
        out.add(ThirdPartyConnection(def: def, connected: false));
        continue;
      }
      final String? key = await _secrets.read(_keyKey(def.id));
      final bool connected = key != null && key.trim().isNotEmpty;
      out.add(
        ThirdPartyConnection(
          def: def,
          connected: connected,
          accountLabel: connected
              ? await _secrets.read(_labelKey(def.id))
              : null,
          connectedAt: connected
              ? DateTime.tryParse(await _secrets.read(_atKey(def.id)) ?? '')
              : null,
        ),
      );
    }
    return out;
  }

  /// 校验通过才保存密钥; 校验失败什么都不落盘。
  Future<ThirdPartyConnection> connect(
    ThirdPartyConnectorDef def,
    String rawKey,
  ) async {
    if (!def.canConnect) {
      throw ThirdPartyConnectException('${def.name} 即将支持, 还不能连接');
    }
    final String key = rawKey.trim();
    if (key.isEmpty) {
      throw const ThirdPartyConnectException('请先粘贴密钥');
    }
    final String? label = await _verifier(def, key);
    final DateTime now = DateTime.now();
    await _secrets.write(_keyKey(def.id), key);
    if (label != null && label.trim().isNotEmpty) {
      await _secrets.write(_labelKey(def.id), label.trim());
    } else {
      await _secrets.delete(_labelKey(def.id));
    }
    await _secrets.write(_atKey(def.id), now.toIso8601String());
    return ThirdPartyConnection(
      def: def,
      connected: true,
      accountLabel: label?.trim().isEmpty ?? true ? null : label!.trim(),
      connectedAt: now,
    );
  }

  /// 断开: 删密钥与连接记录。
  Future<void> disconnect(ThirdPartyConnectorDef def) async {
    await _secrets.delete(_keyKey(def.id));
    await _secrets.delete(_labelKey(def.id));
    await _secrets.delete(_atKey(def.id));
  }

  /// 供本机后续调用取密钥 (只在本机进程内使用, 不外发 Hub)。
  Future<String?> readKey(String connectorId) =>
      _secrets.read(_keyKey(connectorId));
}

final Provider<ThirdPartyConnectorStore> thirdPartyConnectorStoreProvider =
    Provider<ThirdPartyConnectorStore>((ref) => ThirdPartyConnectorStore());

/// GitHub whoami 响应 -> 登录名; 形状不对返回 null。
String? githubAccountLabel(Object? data) {
  if (data is Map) {
    final Object? login = data['login'];
    if (login is String && login.trim().isNotEmpty) return login.trim();
  }
  return null;
}

/// Crosswalk account whoami 响应 -> 账号标识。
/// 响应形状以文本/字段混合为主, 只挑明确的标识字段, 挑不到返回 null
/// (连接本身仍以 HTTP 200 为准)。
String? crosswalkAccountLabel(Object? data) {
  if (data is Map) {
    for (final String field in <String>[
      'account',
      'name',
      'username',
      'handle',
      'email',
    ]) {
      final Object? value = data[field];
      if (value is String && value.trim().isNotEmpty) return value.trim();
    }
    final Object? nested = data['user'] ?? data['identity'];
    if (nested is Map) return crosswalkAccountLabel(nested);
  }
  return null;
}

/// 默认校验: 直连对方官方接口, 密钥只进 Authorization 头,
/// 不进 URL、不进日志。报错文案不带密钥与响应原文。
Future<String?> verifyThirdPartyKey(
  ThirdPartyConnectorDef def,
  String key, {
  Dio? dio,
}) async {
  final Dio client =
      dio ??
      Dio(
        BaseOptions(
          connectTimeout: AppConfig.connectTimeout,
          receiveTimeout: AppConfig.receiveTimeout,
          // 状态码自己判, 避免 Dio 异常里带响应体往上冒。
          validateStatus: (int? status) => status != null,
        ),
      );
  try {
    switch (def.id) {
      case 'github':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://api.github.com/user',
          options: Options(
            headers: <String, String>{
              'Authorization': 'Bearer $key',
              'Accept': 'application/vnd.github+json',
            },
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return githubAccountLabel(resp.data);
      case 'crosswalk':
        final Response<dynamic> resp = await client.post<dynamic>(
          'https://mcp.crosswalk.to/v1/account',
          data: <String, String>{'action': 'whoami'},
          options: Options(
            headers: <String, String>{
              'Authorization': 'Bearer $key',
              'Content-Type': 'application/json',
            },
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return crosswalkAccountLabel(resp.data);
      default:
        throw ThirdPartyConnectException('${def.name} 即将支持, 还不能连接');
    }
  } on ThirdPartyConnectException {
    rethrow;
  } on DioException {
    // 不透传 Dio 异常细节 (可能带请求头), 只给类别文案。
    throw ThirdPartyConnectException('连不上 ${def.name}, 请检查网络后重试');
  }
}

void _throwForStatus(ThirdPartyConnectorDef def, int? statusCode) {
  if (statusCode == 200) return;
  if (statusCode == 401 || statusCode == 403) {
    throw ThirdPartyConnectException('${def.name} 拒绝了这个密钥, 请确认密钥没填错、没过期');
  }
  throw ThirdPartyConnectException(
    '${def.name} 校验失败 (HTTP ${statusCode ?? '未知'}), 请稍后重试',
  );
}
