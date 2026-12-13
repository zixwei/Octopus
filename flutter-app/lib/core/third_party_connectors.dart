import 'dart:convert';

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
    this.logoAsset,
    this.defaultBaseUrl = '',
    this.keyOptional = false,
    this.loopbackOnly = false,
  });

  final String id;
  final String name;
  final String description;
  final ThirdPartyAuthKind authKind;

  /// 密钥输入框提示 (如去哪里拿密钥), 不含任何真实密钥。
  final String keyHint;
  final String keyHelp;

  /// 官方品牌 logo 资产路径 (assets/connectors/), 深色底可辨。
  final String? logoAsset;

  /// 本机服务默认地址 (Magpie 本机模型网关), 非空时连接表单可改。
  final String defaultBaseUrl;

  /// 密钥可选 (本机网关可无密钥探活)。
  final bool keyOptional;

  /// 服务地址只许本机回环 (Magpie 本机网关): 防密钥随 Authorization
  /// 头被发往任意主机。
  final bool loopbackOnly;

  bool get hasBaseUrl => defaultBaseUrl.isNotEmpty;

  bool get canConnect => authKind == ThirdPartyAuthKind.apiKey;
}

/// 可添加的第三方连接目录。顺序即页面展示顺序。
const List<ThirdPartyConnectorDef> thirdPartyConnectorCatalog =
    <ThirdPartyConnectorDef>[
  ThirdPartyConnectorDef(
    id: 'github',
    logoAsset: 'assets/connectors/logo-github.png',
    name: 'GitHub',
    description: '仓库、Issue 与 PR',
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: 'Personal Access Token',
    keyHelp: '在 GitHub 设置里生成 Personal Access Token 后粘贴到这里。'
        '令牌只存在这台电脑的安全存储里, 不会发给 Hub。',
  ),
  ThirdPartyConnectorDef(
    id: 'crosswalk',
    logoAsset: 'assets/connectors/logo-crosswalk.png',
    name: 'Crosswalk',
    description: '消息板、任务与共享文件',
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: 'Crosswalk API 密钥',
    keyHelp: '在 Crosswalk 的密钥页生成 API 密钥后粘贴到这里。'
        '密钥只存在这台电脑的安全存储里, 不会发给 Hub。',
  ),
  ThirdPartyConnectorDef(
    id: 'gemini',
    logoAsset: 'assets/connectors/logo-gemini.png',
    name: 'Gemini',
    description: 'Google AI 助手/模型: API 密钥接入, 连接码加入成员',
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: 'Gemini API 密钥',
    keyHelp: 'Gemini 是 Google 的 AI 助手/模型产品: 这里填 Gemini API 密钥'
        '(Google AI Studio 生成) 做校验与本机保存, 不会发给 Hub。'
        '让 Gemini 成为 Octopus 成员: 在 Agents 页添加成员并生成连接码, '
        '由 Gemini CLI/运行环境凭连接码 redeem 并盯收件箱。',
  ),
  ThirdPartyConnectorDef(
    id: 'antigravity',
    logoAsset: 'assets/connectors/logo-antigravity.png',
    name: 'Antigravity',
    description: 'Google 本地 agent 开发环境: MCP + 本机直连 Hub',
    authKind: ThirdPartyAuthKind.comingSoon,
    keyHelp: 'Antigravity 是 Google 的本地 agent 开发环境 (App/IDE/CLI), '
        '没有 API 密钥可填: 在 Agents 页添加成员生成连接码, 按 '
        'docs/gemini-antigravity-connect.md 的 Antigravity 一节, '
        '在本机 redeem 并配 MCP, 直连本机 Hub 盯收件箱。',
  ),
  ThirdPartyConnectorDef(
    id: 'cue',
    logoAsset: 'assets/connectors/logo-cue.png',
    name: 'Cue',
    description: 'Manus 云端个人 agent: 连接码加入成员',
    authKind: ThirdPartyAuthKind.comingSoon,
    keyHelp: 'Cue 是 Manus 的云端个人 agent 产品 (cue.im), '
        '没有 API 密钥可填: 在 Agents 页添加成员并生成连接码, '
        '把连接码发给 Cue agent, 由它凭连接码 redeem 自报 Cue 产品, '
        '再按 docs/cue-connect.md 盯收件箱回复。',
  ),
  ThirdPartyConnectorDef(
    id: 'manus',
    logoAsset: 'assets/connectors/logo-manus.png',
    name: 'Manus',
    description: '云端 agent: 连接码加入成员, 官方 Custom MCP',
    authKind: ThirdPartyAuthKind.comingSoon,
    keyHelp: 'Manus 是云端 agent 产品 (manus.im): 在 Agents 页添加成员'
        '并生成连接码, 把连接码发给 Manus 任务, 由它凭连接码 redeem '
        '自报 Manus 产品, 再按 docs/cue-connect.md 盯收件箱回复。'
        '官方接入走 Manus Connectors / Custom MCP。',
  ),
  ThirdPartyConnectorDef(
    id: 'magpie',
    logoAsset: 'assets/connectors/logo-magpie.png',
    name: 'Magpie',
    description: '本机模型网关',
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: '网关密钥 (可选)',
    keyHelp: 'Magpie 是这台电脑上的本机模型网关, 默认地址 '
        'http://127.0.0.1:8321, 可改。密钥可不填; 填了只存在这台电脑的'
        '安全存储里, 不会发给 Hub。连接时会探活模型列表。',
    defaultBaseUrl: 'http://127.0.0.1:8321',
    keyOptional: true,
    loopbackOnly: true,
  ),
  ThirdPartyConnectorDef(
    id: 'google-workspace',
    logoAsset: 'assets/connectors/logo-google-workspace.png',
    name: 'Google Workspace',
    description: 'Gmail、Calendar 与 Drive',
    authKind: ThirdPartyAuthKind.comingSoon,
  ),
  ThirdPartyConnectorDef(
    id: 'notion',
    logoAsset: 'assets/connectors/logo-notion.png',
    name: 'Notion',
    description: '页面与数据库',
    authKind: ThirdPartyAuthKind.comingSoon,
  ),
  ThirdPartyConnectorDef(
    id: 'slack',
    logoAsset: 'assets/connectors/logo-slack.png',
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
    this.baseUrl,
  });

  final ThirdPartyConnectorDef def;
  final bool connected;

  /// 校验时对方返回的账号标识 (GitHub 登录名 / Crosswalk 账号名),
  /// 只用于展示"连的是谁", 不是密钥。
  final String? accountLabel;
  final DateTime? connectedAt;
  final String? baseUrl;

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
  String key, {
  String baseUrl,
});

/// 本机回环地址校验: 只许 http/https + 127.0.0.1/localhost/::1
/// (端口可改), 带用户信息的一律拒。合法返回 null, 否则返回中文提示。
String? loopbackBaseUrlError(String rawUrl) {
  const String message =
      'Magpie 是本机网关, 服务地址只能填本机地址 (127.0.0.1、localhost 或 ::1), 端口可改';
  final Uri? uri = Uri.tryParse(rawUrl.trim());
  if (uri == null ||
      (uri.scheme != 'http' && uri.scheme != 'https') ||
      uri.userInfo.isNotEmpty ||
      !<String>{'127.0.0.1', 'localhost', '::1'}
          .contains(uri.host.toLowerCase())) {
    return message;
  }
  return null;
}

class ThirdPartyConnectorStore {
  ThirdPartyConnectorStore({SecretStore? secrets, ThirdPartyVerifier? verifier})
      : _secrets = secrets ?? FlutterSecureSecretStore(),
        _verifier = verifier ?? verifyThirdPartyKey;

  final SecretStore _secrets;
  final ThirdPartyVerifier _verifier;

  static String _keyKey(String id) => 'third_party_connector.$id.key';
  static String _labelKey(String id) => 'third_party_connector.$id.label';
  static String _atKey(String id) => 'third_party_connector.$id.connected_at';
  static String _urlKey(String id) => 'third_party_connector.$id.base_url';

  /// 目录里每家的当前状态 (即将支持的永远未连接)。
  Future<List<ThirdPartyConnection>> listConnections() async {
    final List<ThirdPartyConnection> out = <ThirdPartyConnection>[];
    for (final ThirdPartyConnectorDef def in thirdPartyConnectorCatalog) {
      if (!def.canConnect) {
        out.add(ThirdPartyConnection(def: def, connected: false));
        continue;
      }
      final String? key = await _secrets.read(_keyKey(def.id));
      final String? at = await _secrets.read(_atKey(def.id));
      final bool connected = (key != null && key.trim().isNotEmpty) ||
          (def.keyOptional && at != null && at.isNotEmpty);
      out.add(
        ThirdPartyConnection(
          def: def,
          connected: connected,
          accountLabel:
              connected ? await _secrets.read(_labelKey(def.id)) : null,
          connectedAt: connected ? DateTime.tryParse(at ?? '') : null,
          baseUrl: connected ? await _secrets.read(_urlKey(def.id)) : null,
        ),
      );
    }
    return out;
  }

  /// 校验通过才保存密钥; 校验失败什么都不落盘。
  Future<ThirdPartyConnection> connect(
    ThirdPartyConnectorDef def,
    String rawKey, {
    String baseUrl = '',
  }) async {
    if (!def.canConnect) {
      throw ThirdPartyConnectException('${def.name} 即将支持, 还不能连接');
    }
    final String key = rawKey.trim();
    if (key.isEmpty && !def.keyOptional) {
      throw const ThirdPartyConnectException('请先粘贴密钥');
    }
    final String url =
        baseUrl.trim().isEmpty ? def.defaultBaseUrl : baseUrl.trim();
    if (def.loopbackOnly) {
      final String? error = loopbackBaseUrlError(url);
      if (error != null) throw ThirdPartyConnectException(error);
    }
    final String? label = await _verifier(def, key, baseUrl: url);
    final DateTime now = DateTime.now();
    if (key.isEmpty) {
      await _secrets.delete(_keyKey(def.id));
    } else {
      await _secrets.write(_keyKey(def.id), key);
    }
    if (url.isNotEmpty) {
      await _secrets.write(_urlKey(def.id), url);
    }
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
      baseUrl: url.isEmpty ? null : url,
    );
  }

  /// 断开: 删密钥与连接记录。
  Future<void> disconnect(ThirdPartyConnectorDef def) async {
    await _secrets.delete(_keyKey(def.id));
    await _secrets.delete(_labelKey(def.id));
    await _secrets.delete(_atKey(def.id));
    await _secrets.delete(_urlKey(def.id));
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

/// Gemini models 响应 -> 可用模型数标识; 形状不对返回 null。
String? geminiAccountLabel(Object? data) {
  if (data is Map && data['models'] is List) {
    return '可用模型 ${(data['models'] as List).length} 个';
  }
  return null;
}

/// Magpie /v1/models 响应 -> "N 个模型"; 形状不对返回 null。
String? magpieAccountLabel(Object? data) {
  if (data is Map && data['data'] is List) {
    return '${(data['data'] as List).length} 个模型';
  }
  if (data is List) return '${data.length} 个模型';
  return null;
}

/// 默认校验: 直连对方官方接口, 密钥只进 Authorization 头,
/// 不进 URL、不进日志。报错文案不带密钥与响应原文。
Future<String?> verifyThirdPartyKey(
  ThirdPartyConnectorDef def,
  String key, {
  Dio? dio,
  String baseUrl = '',
}) async {
  final Dio client = dio ??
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
      case 'gemini':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://generativelanguage.googleapis.com/v1beta/models',
          options: Options(
            headers: <String, String>{'x-goog-api-key': key},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return geminiAccountLabel(resp.data);
      case 'magpie':
        final String? loopbackError = loopbackBaseUrlError(
          baseUrl.trim().isEmpty ? def.defaultBaseUrl : baseUrl.trim(),
        );
        if (loopbackError != null) {
          throw ThirdPartyConnectException(loopbackError);
        }
        final String root =
            (baseUrl.trim().isEmpty ? def.defaultBaseUrl : baseUrl.trim())
                .replaceAll(RegExp(r'/+$'), '');
        final String modelsUrl =
            root.endsWith('/v1') ? '$root/models' : '$root/v1/models';
        final Response<dynamic> resp = await client.get<dynamic>(
          modelsUrl,
          options: Options(
            headers: <String, String>{
              if (key.isNotEmpty) 'Authorization': 'Bearer $key',
            },
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return magpieAccountLabel(resp.data);
      default:
        throw ThirdPartyConnectException('${def.name} 即将支持, 还不能连接');
    }
  } on ThirdPartyConnectException {
    rethrow;
  } on DioException {
    // 不透传 Dio 异常细节 (可能带请求头), 只给类别文案。
    throw ThirdPartyConnectException(def.id == 'magpie' ? '连不上 Magpie 本机网关, 请确认它已启动、地址没填错' : '连不上 ${def.name}, 请检查网络后重试');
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

/// 自定义连接器: 用户自己加的服务 (名称/说明/服务地址/图标)。
/// 定义与密钥都只存本机安全存储; 图标为用户上传图片的 base64
/// (限大小), 没上传时页面用默认专属图标。
class CustomConnector {
  const CustomConnector({
    required this.id,
    required this.name,
    this.description = '',
    this.baseUrl = '',
    this.iconBase64,
    this.connected = false,
  });

  final String id;
  final String name;
  final String description;

  /// 服务地址 (可选, 如 https://api.example.com), 只作记录与展示。
  final String baseUrl;

  /// 用户上传图标的 base64 (png/jpg), 为空用默认图标。
  final String? iconBase64;

  /// 是否已保存密钥 (已连接)。
  final bool connected;

  CustomConnector copyWith({bool? connected}) {
    return CustomConnector(
      id: id,
      name: name,
      description: description,
      baseUrl: baseUrl,
      iconBase64: iconBase64,
      connected: connected ?? this.connected,
    );
  }

  Map<String, Object?> toJson() => <String, Object?>{
        'id': id,
        'name': name,
        'description': description,
        'baseUrl': baseUrl,
        if (iconBase64 != null) 'iconBase64': iconBase64,
      };

  static CustomConnector? fromJson(Object? data) {
    if (data is! Map) return null;
    final Object? id = data['id'];
    final Object? name = data['name'];
    if (id is! String || id.isEmpty || name is! String || name.isEmpty) {
      return null;
    }
    String text(Object? v) => v is String ? v : '';
    final Object? icon = data['iconBase64'];
    return CustomConnector(
      id: id,
      name: name,
      description: text(data['description']),
      baseUrl: text(data['baseUrl']),
      iconBase64: icon is String && icon.isNotEmpty ? icon : null,
    );
  }
}

/// 自定义连接器存储: 定义列表 + 每家一把密钥, 全在本机安全存储。
class CustomConnectorStore {
  CustomConnectorStore({SecretStore? secrets})
      : _secrets = secrets ?? FlutterSecureSecretStore();

  final SecretStore _secrets;

  static const String _defsKey = 'custom_connectors.defs';
  static String _keyKey(String id) => 'custom_connectors.$id.key';

  /// 图标 base64 上限 (约 384KB 原图), 防安全存储塞爆。
  static const int maxIconBase64Length = 512 * 1024;

  Future<List<CustomConnector>> _readDefs() async {
    final String? raw = await _secrets.read(_defsKey);
    if (raw == null || raw.trim().isEmpty) return <CustomConnector>[];
    try {
      final Object? decoded = jsonDecode(raw);
      if (decoded is! List) return <CustomConnector>[];
      return decoded
          .map(CustomConnector.fromJson)
          .whereType<CustomConnector>()
          .toList();
    } catch (_) {
      return <CustomConnector>[];
    }
  }

  Future<void> _writeDefs(List<CustomConnector> defs) {
    return _secrets.write(
      _defsKey,
      jsonEncode(defs.map((CustomConnector d) => d.toJson()).toList()),
    );
  }

  Future<List<CustomConnector>> list() async {
    final List<CustomConnector> defs = await _readDefs();
    final List<CustomConnector> out = <CustomConnector>[];
    for (final CustomConnector def in defs) {
      final String? key = await _secrets.read(_keyKey(def.id));
      out.add(
        def.copyWith(connected: key != null && key.trim().isNotEmpty),
      );
    }
    return out;
  }

  /// 新建自定义连接器; [key] 非空时同时保存密钥 (即已连接)。
  Future<CustomConnector> add({
    required String name,
    String description = '',
    String baseUrl = '',
    String? iconBase64,
    String key = '',
  }) async {
    final String trimmedName = name.trim();
    if (trimmedName.isEmpty) {
      throw const ThirdPartyConnectException('请先填连接器名称');
    }
    if (iconBase64 != null && iconBase64.length > maxIconBase64Length) {
      throw const ThirdPartyConnectException('图标图片太大了, 换一张小一点的');
    }
    final List<CustomConnector> defs = await _readDefs();
    final String id =
        'custom-${DateTime.now().microsecondsSinceEpoch.toRadixString(36)}';
    final CustomConnector def = CustomConnector(
      id: id,
      name: trimmedName,
      description: description.trim(),
      baseUrl: baseUrl.trim(),
      iconBase64: iconBase64,
    );
    defs.add(def);
    await _writeDefs(defs);
    if (key.trim().isNotEmpty) {
      await _secrets.write(_keyKey(id), key.trim());
      return def.copyWith(connected: true);
    }
    return def;
  }

  Future<void> connect(String id, String rawKey) async {
    final String key = rawKey.trim();
    if (key.isEmpty) {
      throw const ThirdPartyConnectException('请先粘贴密钥');
    }
    await _secrets.write(_keyKey(id), key);
  }

  /// 断开: 只删密钥, 定义保留, 需要时重新粘贴。
  Future<void> disconnect(String id) => _secrets.delete(_keyKey(id));

  /// 删除: 定义与密钥一起删。
  Future<void> delete(String id) async {
    final List<CustomConnector> defs = await _readDefs();
    defs.removeWhere((CustomConnector d) => d.id == id);
    await _writeDefs(defs);
    await _secrets.delete(_keyKey(id));
  }

  Future<String?> readKey(String id) => _secrets.read(_keyKey(id));
}

final Provider<CustomConnectorStore> customConnectorStoreProvider =
    Provider<CustomConnectorStore>((ref) => CustomConnectorStore());
