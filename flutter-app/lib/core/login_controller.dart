import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'account_profile.dart';
import 'google_oauth.dart';
import 'l10n.dart';
import 'app_log.dart';

/// App 首启登录 (docs/google-login.md): 登录页 -> Google 登录 / 跳过先本地使用。
///
/// 本地只存一条登录身份 (vendor=google + SHA-256(sub) + 头像首字母/URL + 打码邮箱),
/// 不存任何 token, 也不存完整邮箱; 重启时读这条记录即视为已登录, 不再连 Google。
/// 发给 Hub 的只有 vendor + account_ref_hash (见 identity_binding.dart)。

const String kLoginVendorGoogle = 'google';

final RegExp _hex64 = RegExp(r'^[0-9a-f]{64}$');

/// account_ref_hash = SHA-256(Google sub) 的小写十六进制, 与 Hub 侧
/// ACCOUNT_REF_HASH_PATTERN 一致。
String accountRefHashOf(String sub) => sha256.convert(utf8.encode(sub)).toString();

/// 头像首字母: 邮箱本地部分的第一个字符 (大写); 没有邮箱时为 '?'。
String avatarInitialOf(String? email) {
  final String local = (email ?? '').split('@').first.trim();
  if (local.isEmpty) return '?';
  return String.fromCharCode(local.runes.first).toUpperCase();
}

/// 打码邮箱: 首字符 + *** + @域名, 例如 x***@example.com; 无效输入返回空串。
String maskEmail(String? email) {
  final String value = (email ?? '').trim();
  final int at = value.indexOf('@');
  if (at <= 0 || at == value.length - 1) return '';
  return '${String.fromCharCode(value.runes.first)}***${value.substring(at)}';
}

/// 本地缓存头像的 base64 校验: 能解码且不超上限才留, 其余当没有。
String validAvatarBase64(dynamic value) {
  if (value is! String || value.isEmpty) return '';
  // 先按编码长度拦超限 (base64 约 4/3 膨胀), 不先解码再查。
  if (value.length > ((kMaxAvatarBytes + 2) ~/ 3) * 4) return '';
  try {
    final Uint8List bytes = base64Decode(value);
    if (bytes.isEmpty || bytes.length > kMaxAvatarBytes) return '';
    return value;
  } on FormatException {
    return '';
  }
}

@immutable
class LoginIdentity {
  const LoginIdentity({
    required this.vendor,
    required this.accountRefHash,
    required this.avatarInitial,
    this.avatarUrl = '',
    this.avatarBytesBase64 = '',
    this.maskedEmail = '',
    required this.signedInAt,
  });

  factory LoginIdentity.fromGoogleAccount(GoogleAccount account, DateTime now) {
    return LoginIdentity(
      vendor: kLoginVendorGoogle,
      accountRefHash: accountRefHashOf(account.sub),
      avatarInitial: avatarInitialOf(account.email),
      avatarUrl: account.pictureUrl ?? '',
      maskedEmail: maskEmail(account.email),
      signedInAt: now.toUtc(),
    );
  }

  final String vendor;
  final String accountRefHash;
  final String avatarInitial;

  /// Google 头像 URL, 只存本地显示; 空串 = 无头像, 回退字母占位。
  final String avatarUrl;

  /// 头像图片的本地缓存 (base64), 登录/启动时抓一次存下; 显示优先用它,
  /// 不依赖头像 CDN 当场可达。空串 = 还没抓到, 显示走 URL 再回退字母。
  final String avatarBytesBase64;

  // 解码缓存 (B2): 同一账号同一 base64 只解码一次, 跨气泡共享同一
  // Uint8List 实例, MemoryImage 缓存才命中; 切账号/换图按
  // accountRefHash+base64 内容键失效, 不串图。只留最近一条。
  static String _bytesCacheAccount = '';
  static String _bytesCacheSource = '';
  static Uint8List? _bytesCache;

  Uint8List? get avatarBytes {
    // 守卫与生产入口一致但不重复解码 (保 B2 缓存): 先按编码长度
    // 拦超限, 解码后按字节数再拦; 非法串解码失败回 null。
    if (avatarBytesBase64.isEmpty ||
        avatarBytesBase64.length > ((kMaxAvatarBytes + 2) ~/ 3) * 4) {
      return null;
    }
    if (accountRefHash == _bytesCacheAccount &&
        identical(avatarBytesBase64, _bytesCacheSource)) {
      return _bytesCache;
    }
    if (accountRefHash == _bytesCacheAccount &&
        avatarBytesBase64 == _bytesCacheSource) {
      return _bytesCache;
    }
    Uint8List? decoded;
    try {
      decoded = base64Decode(avatarBytesBase64);
      if (decoded.isEmpty || decoded.length > kMaxAvatarBytes) {
        decoded = null;
      }
    } on FormatException {
      decoded = null;
    }
    _bytesCacheAccount = accountRefHash;
    _bytesCacheSource = avatarBytesBase64;
    _bytesCache = decoded;
    return decoded;
  }

  /// 测试隔离: 清解码缓存, 不让用例间串状态。
  static void debugClearAvatarBytesCache() {
    _bytesCacheAccount = '';
    _bytesCacheSource = '';
    _bytesCache = null;
  }

  LoginIdentity withAvatarBytes(Uint8List bytes) => LoginIdentity(
        vendor: vendor,
        accountRefHash: accountRefHash,
        avatarInitial: avatarInitial,
        avatarUrl: avatarUrl,
        avatarBytesBase64: base64Encode(bytes),
        maskedEmail: maskedEmail,
        signedInAt: signedInAt,
      );
  final String maskedEmail;
  final DateTime signedInAt;

  Map<String, dynamic> toJson() => <String, dynamic>{
        'vendor': vendor,
        'account_ref_hash': accountRefHash,
        'avatar_initial': avatarInitial,
        'avatar_url': avatarUrl,
        'avatar_bytes': avatarBytesBase64,
        'masked_email': maskedEmail,
        'signed_in_at': signedInAt.toIso8601String(),
      };

  /// 存储内容损坏 / 版本不认识时返回 null (按未登录处理, 不崩)。
  static LoginIdentity? tryParse(String? raw) {
    if (raw == null || raw.isEmpty) return null;
    try {
      final dynamic decoded = jsonDecode(raw);
      if (decoded is! Map) return null;
      final dynamic vendor = decoded['vendor'];
      final dynamic hash = decoded['account_ref_hash'];
      if (vendor != kLoginVendorGoogle || hash is! String || !_hex64.hasMatch(hash)) {
        return null;
      }
      final dynamic initial = decoded['avatar_initial'];
      final dynamic avatarUrl = decoded['avatar_url'];
      final dynamic avatarBytes = decoded['avatar_bytes'];
      final dynamic masked = decoded['masked_email'];
      final dynamic at = decoded['signed_in_at'];
      return LoginIdentity(
        vendor: kLoginVendorGoogle,
        accountRefHash: hash,
        avatarInitial: initial is String && initial.isNotEmpty ? initial : '?',
        avatarUrl: validAvatarUrl(avatarUrl) ?? '',
        avatarBytesBase64: validAvatarBase64(avatarBytes),
        maskedEmail: masked is String ? masked : '',
        signedInAt: (at is String ? DateTime.tryParse(at) : null) ??
            DateTime.fromMillisecondsSinceEpoch(0, isUtc: true),
      );
    } on FormatException {
      return null;
    }
  }
}

/// 登录状态的持久化 (正式环境 flutter_secure_storage; 测试用内存实现)。
abstract class LoginStorage {
  Future<String?> read(String key);

  Future<void> write(String key, String value);

  Future<void> delete(String key);
}

class SecureLoginStorage implements LoginStorage {
  SecureLoginStorage({FlutterSecureStorage? storage})
      : _storage = storage ?? const FlutterSecureStorage();

  final FlutterSecureStorage _storage;

  @override
  Future<String?> read(String key) => _storage.read(key: key);

  @override
  Future<void> write(String key, String value) => _storage.write(key: key, value: value);

  @override
  Future<void> delete(String key) => _storage.delete(key: key);
}

class MemoryLoginStorage implements LoginStorage {
  final Map<String, String> values = <String, String>{};

  /// 模拟安全存储不可用。
  bool fail = false;

  /// 模拟指定键写入失败 (部分写分歧回归测试)。
  final Set<String> failWriteKeys = <String>{};

  /// 模拟指定键删除失败 (部分写分歧回归测试)。
  final Set<String> failDeleteKeys = <String>{};

  /// 模拟指定键读取失败 (属主认定回归测试)。
  final Set<String> failReadKeys = <String>{};

  @override
  Future<String?> read(String key) async {
    if (fail || failReadKeys.contains(key)) {
      throw StateError('storage unavailable');
    }
    return values[key];
  }

  @override
  Future<void> write(String key, String value) async {
    if (fail || failWriteKeys.contains(key)) {
      throw StateError('storage unavailable');
    }
    values[key] = value;
  }

  @override
  Future<void> delete(String key) async {
    if (fail || failDeleteKeys.contains(key)) {
      throw StateError('storage unavailable');
    }
    values.remove(key);
  }
}

/// restoring: 启动时读本地记录; needsChoice: 显示登录页;
/// signingIn: 已拉起浏览器等回调; signedIn: 已登录; localOnly: 选了"跳过, 先本地使用"。
enum LoginPhase { restoring, needsChoice, signingIn, signedIn, localOnly }

/// 登录成功 (以及已登录状态下进入主壳) 后调用, 用于把身份绑到 Hub 成员订阅。
typedef LoginIdentityHook = Future<void> Function(LoginIdentity identity);

/// 抓头像字节 (默认 fetchAvatarBytes); 测试注入假实现。
typedef AvatarFetcher = Future<Uint8List?> Function(String url);

/// 全 app 共用的登录控制器 (main.dart 的 loginController 即此实例)。
/// 聊天气泡等深层组件直接监听它取 Google 头像, 不经页面层层传参。
final LoginController sharedLoginController =
    LoginController(flow: GoogleDesktopSignIn());

class LoginController extends ChangeNotifier {
  LoginController({
    required GoogleSignInFlow flow,
    LoginStorage? storage,
    DateTime Function()? clock,
    AvatarFetcher? avatarFetcher,
  })  : _flow = flow,
        _storage = storage ?? SecureLoginStorage(),
        _clock = clock ?? DateTime.now,
        _avatarFetcher = avatarFetcher ?? fetchAvatarBytes;

  /// 旧版单账号身份键。仍双写保持降级兼容, 但读取优先走
  /// 按账号分键的记录 (见 [identityKeyFor])。
  static const String keyIdentity = 'login_identity_v1';
  static const String keySkipped = 'login_skipped_v1';

  /// 当前活跃账号档案指针与已知账号档案清单 (多账号隔离)。
  static const String keyActiveProfile = 'login_active_profile_v1';
  static const String keyKnownProfiles = 'login_known_profiles_v1';

  /// 某账号身份记录的安全存储键: 每账号一条, 互不覆盖。
  static String identityKeyFor(AccountProfileId profile) =>
      profile.scopedKey(keyIdentity);

  /// 身份对应的账号档案; 身份不合法时 null。
  static AccountProfileId? profileOf(LoginIdentity identity) =>
      AccountProfileId.fromIdentity(
        vendor: identity.vendor,
        accountRefHash: identity.accountRefHash,
      );

  final GoogleSignInFlow _flow;
  final LoginStorage _storage;
  final DateTime Function() _clock;
  final AvatarFetcher _avatarFetcher;

  LoginPhase _phase = LoginPhase.restoring;
  LoginPhase _phaseBeforeSignIn = LoginPhase.needsChoice;
  LoginIdentity? _identity;
  String? _message;
  bool _configured = false;

  /// 当前活跃账号档案: 已登录 = 该 Google 账号的档案, 本地 /
  /// 未登录 = local。App 据此切换内嵌 Hub 的数据目录
  /// (EmbeddedHubController.switchProfile), 单聊数据不串台。
  AccountProfileId _activeProfile = AccountProfileId.local;

  /// 本机登录过的账号档案清单 (不含 local), 供切账号用。
  List<AccountProfileId> _knownProfiles = <AccountProfileId>[];

  /// 旧版单账号 Hub 数据的属主档案, restore 时按旧版身份认定
  /// (有旧身份 = 该账号, 真没有 = local), 之后不随登录变化。
  /// null = 属主未知 (旧身份存在但不合法 / 读取失败): 认领必须
  /// 推迟且不写归属标记, 不能默认 local 把别人的数据错归
  /// (R1)。首次认领尝试把它写进磁盘归属标记, 不可重归属 (见
  /// account_profile.dart adoptLegacyHubDataDir)。
  AccountProfileId? _legacyHubOwner;

  /// 会话代际: 每次登录 / 切换 / 退出 / 跳过都递增。异步补抓
  /// 头像落盘前核对代际, 会话已变就放弃落盘, 不把旧账号身份
  /// 写回活跃指针 (F4a 异步变体)。
  int _sessionGeneration = 0;

  /// 存储变更单队列 (R3): persist / signOut / switch / skip 等
  /// 全部串行执行, 晚到的异步落盘不能复活已删记录或撤销切换。
  /// 前一个操作抛错不堵死队列, 下一个照常跑。
  Future<void> _mutationQueue = Future<void>.value();

  Future<T> _serialized<T>(Future<T> Function() op) {
    final Future<T> result = _mutationQueue.then((_) => op());
    _mutationQueue = result.then<void>((_) {}, onError: (Object _) {});
    return result;
  }

  /// 由 App 注入 (main.dart): 把登录身份绑到成员订阅。失败不影响登录状态。
  LoginIdentityHook? onIdentityReady;

  LoginPhase get phase => _phase;
  LoginIdentity? get identity => _identity;

  /// 当前活跃账号档案 (数据目录隔离的依据, 见 account_profile.dart)。
  AccountProfileId get activeProfile => _activeProfile;

  /// 旧版 Hub 数据属主 (restore 时认定, 见 [_legacyHubOwner]);
  /// null = 未知, 认领须推迟。
  AccountProfileId? get legacyHubOwner => _legacyHubOwner;

  /// 本机登录过的账号档案 (不含 local), 最近登录的在前。
  List<AccountProfileId> get knownProfiles =>
      List<AccountProfileId>.unmodifiable(_knownProfiles);

  /// 最近一次给用户看的提示 (取消 / 失败原因), 没有为 null。
  String? get message => _message;

  /// oauth_config.json 是否已填入真实 client (占位符 = false)。
  bool get configured => _configured;
  bool get isSignedIn => _phase == LoginPhase.signedIn && _identity != null;

  /// 已登录但本地身份里没有头像 URL: 旧版本 (profile scope 上线前)
  /// 登录存下的身份就是这样, 启动补抓无 URL 可抓, 永远只显示字母
  /// (真机 0.1.15 仍是字母 Z)。只能重新登录一次拿 picture。
  bool get needsAvatarRefresh =>
      isSignedIn && _identity!.avatarUrl.isEmpty;

  /// 有头像 URL 但本地字节还没抓到 (CDN 当时不可达): 可重试补抓,
  /// 不必重新登录。
  bool get needsAvatarBackfill =>
      isSignedIn &&
      _identity!.avatarUrl.isNotEmpty &&
      _identity!.avatarBytesBase64.isEmpty;

  /// 启动门据此决定是否先显示登录页。
  bool get showsLoginPage =>
      _phase == LoginPhase.needsChoice || _phase == LoginPhase.signingIn;

  /// 把身份写进它自己账号的条目 + 已知清单, 活跃指针作为提交
  /// 点 (F4a): 提交前任一步失败, 已写的条目/清单回滚到原值,
  /// 持久化状态仍指向旧账号, 内存状态也不翻, 调用方保留旧
  /// 会话。旧版单键 (降级兼容) 在提交后最佳努力双写: 它写
  /// 失败不推翻已提交的指针, 也不能在提交前先改, 否则失败
  /// 时重启会把旧数据属主认成新账号。提交前失败向上抛。
  /// [stillValid] 给异步补抓用: 提交前会话已变就回滚并返回
  /// false, 不抛错。
  Future<bool> _persistIdentity(
    LoginIdentity identity, {
    bool Function()? stillValid,
  }) async {
    final AccountProfileId? profile = profileOf(identity);
    final String raw = jsonEncode(identity.toJson());
    if (profile == null) {
      await _storage.write(keyIdentity, raw);
      return true;
    }
    final List<AccountProfileId> nextKnown = <AccountProfileId>[
      profile,
      ..._knownProfiles.where((AccountProfileId p) => p != profile),
    ].take(32).toList(); // 清单封顶, 防无限增长 (M4)。
    final String recordKey = identityKeyFor(profile);
    // 先读原值供回滚; 读失败就还没改任何东西, 直接向上抛。
    final String? prevRecord = await _storage.read(recordKey);
    final String? prevKnown = await _storage.read(keyKnownProfiles);
    final List<String> written = <String>[];
    Future<void> rollback() async {
      for (final String key in written.reversed) {
        final String? prev = key == recordKey ? prevRecord : prevKnown;
        try {
          if (prev == null) {
            await _storage.delete(key);
          } else {
            await _storage.write(key, prev);
          }
        } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);
          // 回滚尽力而为: 指针未提交, 重启仍以旧指针为准。
        }
      }
    }

    try {
      await _storage.write(recordKey, raw);
      written.add(recordKey);
      await _storage.write(
        keyKnownProfiles,
        jsonEncode(nextKnown.map((AccountProfileId p) => p.value).toList()),
      );
      written.add(keyKnownProfiles);
      if (stillValid != null && !stillValid()) {
        await rollback();
        return false;
      }
      await _storage.write(keyActiveProfile, profile.value); // 提交点。
    } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);
      await rollback();
      rethrow;
    }
    _activeProfile = profile;
    _knownProfiles = nextKnown;
    try {
      await _storage.write(keyIdentity, raw); // 降级兼容, 最佳努力。
    } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);
      // 指针已提交; 旧单键滞后只影响降级版读取, 下次落盘再双写。
    }
    return true;
  }

  List<AccountProfileId> _parseKnownProfiles(String? raw) {
    try {
      final dynamic decoded = raw == null ? null : jsonDecode(raw);
      if (decoded is! List) return <AccountProfileId>[];
      final List<AccountProfileId> out = <AccountProfileId>[];
      for (final dynamic item in decoded) {
        final AccountProfileId? p =
            item is String ? AccountProfileId.tryParse(item) : null;
        if (p != null && !p.isLocal && !out.contains(p)) out.add(p);
      }
      return out.take(32).toList();
    } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);
      return <AccountProfileId>[];
    }
  }

  Future<void> restore() => _serialized(_restore);

  Future<void> _restore() async {
    try {
      _configured = await _flow.isConfigured();
    } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);
      _configured = false;
    }
    LoginPhase next = LoginPhase.needsChoice;
    LoginIdentity? identity;
    bool ownerDerived = false;
    try {
      // R1: 属主认定区分真不存在 / 存在但不合法 / 读取失败。
      // 只有真不存在才默认 local; 后两者属主未知 (null), 认领
      // 推迟且不写标记, 不能把账号 A 的旧数据错归 local。
      String? knownRaw;
      String? legacyRaw;
      bool ownerReadFailed = false;
      try {
        knownRaw = await _storage.read(keyKnownProfiles);
      } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);
        ownerReadFailed = true;
      }
      try {
        legacyRaw = await _storage.read(keyIdentity);
      } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);
        ownerReadFailed = true;
      }
      _knownProfiles = _parseKnownProfiles(knownRaw);
      final LoginIdentity? legacyIdentity = LoginIdentity.tryParse(legacyRaw);
      if (ownerReadFailed) {
        _legacyHubOwner = null;
      } else if (legacyRaw == null) {
        _legacyHubOwner = AccountProfileId.local;
      } else if (legacyIdentity == null) {
        _legacyHubOwner = null;
      } else {
        _legacyHubOwner = profileOf(legacyIdentity);
      }
      ownerDerived = true;
      // 优先按活跃档案读它自己的身份条目; 没有指针 (旧版本
      // 升级) 时读旧版单键并认领成该账号的档案记录。
      // F3: 区分指针真不存在与指针存在但不合法。损坏/截断的
      // 指针不能当成"从没写过指针"去复活旧版单键身份。
      final String? rawPointer = await _storage.read(keyActiveProfile);
      final AccountProfileId? active = AccountProfileId.tryParse(rawPointer);
      final bool pointerAbsent = rawPointer == null;
      final bool pointerInvalid = !pointerAbsent && active == null;
      if (active != null && !active.isLocal) {
        identity = LoginIdentity.tryParse(
            await _storage.read(identityKeyFor(active)));
        if (identity != null && profileOf(identity) == active) {
          _activeProfile = active;
        } else {
          identity = null; // 指针与记录对不上: 不串用别人的身份。
        }
      }
      if (identity == null && pointerAbsent && knownRaw == null) {
        // 真正的旧版本升级 (指针与已知清单都从没写过) 才认领
        // 旧版单键; 指针不合法、指针明确是 local、或已知清单
        // 已存在时都不复活旧身份 (fail-closed)。
        identity = legacyIdentity;
        if (identity != null) {
          final AccountProfileId? profile = profileOf(identity);
          if (profile != null) {
            _activeProfile = profile;
            try {
              await _persistIdentity(identity);
            } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);
              // 认领写不进去不影响本次登录态, 下次启动再认领。
              // 指针仍不存在且旧单键仍在, 重启仍认领同一账号。
              _activeProfile = profile;
            }
          }
        }
      }
      if (identity != null) {
        next = LoginPhase.signedIn;
      } else if (!pointerInvalid &&
          await _storage.read(keySkipped) == '1') {
        _activeProfile = AccountProfileId.local;
        next = LoginPhase.localOnly;
      } else {
        _activeProfile = AccountProfileId.local;
      }
    } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);
      // 安全存储不可用: 显示登录页, "跳过"仍可用 (只是不能记住)。
      if (!ownerDerived) _legacyHubOwner = null;
      identity = null;
      _activeProfile = AccountProfileId.local;
      next = LoginPhase.needsChoice;
    }
    _sessionGeneration++;
    _identity = identity;
    _phase = next;
    notifyListeners();
    if (identity != null) unawaited(_backfillAvatar(identity));
  }

  /// 切到本机已登录过的另一个账号 (或 local): 读该账号自己的
  /// 身份记录恢复会话, 不连 Google, 不动其他账号的记录与数据
  /// 目录。目标账号没有可用记录时返回 false, 状态不变。
  /// 切完 App 监听 activeProfile 变化去换 Hub 数据目录。
  Future<bool> switchAccount(AccountProfileId target) =>
      _serialized(() => _switchAccount(target));

  Future<bool> _switchAccount(AccountProfileId target) async {
    if (_phase == LoginPhase.signingIn || _phase == LoginPhase.restoring) {
      return false;
    }
    if (target == _activeProfile &&
        (_phase == LoginPhase.signedIn || _phase == LoginPhase.localOnly)) {
      return true;
    }
    try {
      if (target.isLocal) {
        final String? prevSkipped = await _storage.read(keySkipped);
        await _storage.write(keySkipped, '1');
        try {
          await _storage.write(keyActiveProfile, target.value); // 提交点。
        } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);
          // 指针未提交: skipped 回滚, 重启仍是旧账号会话。
          try {
            if (prevSkipped == null) {
              await _storage.delete(keySkipped);
            } else {
              await _storage.write(keySkipped, prevSkipped);
            }
          } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);}
          rethrow;
        }
        _sessionGeneration++;
        _activeProfile = target;
        _identity = null;
        _message = null;
        _phase = LoginPhase.localOnly;
        notifyListeners();
        return true;
      }
      final LoginIdentity? identity =
          LoginIdentity.tryParse(await _storage.read(identityKeyFor(target)));
      if (identity == null || profileOf(identity) != target) return false;
      // F4a: 先提交指针再清 skipped。提交失败时内存与磁盘都
      // 保留旧会话; skipped 删除失败只残留无害标记, restore
      // 以指针为准, 不报切换失败造成内存/磁盘分歧。
      await _persistIdentity(identity);
      try {
        await _storage.delete(keySkipped);
      } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);}
      _sessionGeneration++;
      _identity = identity;
      _message = null;
      _phase = LoginPhase.signedIn;
      notifyListeners();
      unawaited(_backfillAvatar(identity));
      unawaited(syncIdentity());
      return true;
    } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);
      return false;
    }
  }

  /// 有头像 URL 但还没本地缓存时抓一次存下 (旧版本登录的身份、或上次
  /// 没抓到)。尽力而为: 失败就继续字母/URL 显示, 下次启动再试。
  Future<void> _backfillAvatar(LoginIdentity identity) async {
    if (identity.avatarUrl.isEmpty || identity.avatarBytesBase64.isNotEmpty) {
      return;
    }
    final int generation = _sessionGeneration;
    final Uint8List? bytes = await _avatarFetcher(identity.avatarUrl);
    if (bytes == null || bytes.isEmpty || bytes.length > kMaxAvatarBytes) {
      return;
    }
    final LoginIdentity? current = _identity;
    if (generation != _sessionGeneration ||
        current == null ||
        current.accountRefHash != identity.accountRefHash) {
      return; // 抓取期间已切账号/退出: 不回写旧身份。
    }
    final LoginIdentity updated = current.withAvatarBytes(bytes);
    _identity = updated;
    notifyListeners();
    try {
      await _serialized(
        () => _persistIdentity(
          updated,
          stillValid: () =>
              generation == _sessionGeneration &&
              _identity?.accountRefHash == identity.accountRefHash,
        ),
      );
    } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);
      // 存不下只影响下次启动, 本次显示已用上。
    }
  }

  /// 设置页"重试获取头像": 有 URL 没字节时手动再抓一次。
  Future<void> retryAvatarBackfill() async {
    final LoginIdentity? identity = _identity;
    if (identity == null || !needsAvatarBackfill) return;
    await _backfillAvatar(identity);
  }

  Future<void> signInWithGoogle() async {
    // 已登录但缺头像 URL 的旧身份允许重新登录刷新 (needsAvatarRefresh);
    // 失败/取消回 signedIn, 原身份不丢。其他已登录状态不重复登录。
    if (_phase != LoginPhase.needsChoice &&
        _phase != LoginPhase.localOnly &&
        !needsAvatarRefresh) {
      return;
    }
    if (!_configured) {
      _message = tr('Google 登录尚未配置 (见 docs/google-login.md), 可先本地使用');
      notifyListeners();
      return;
    }
    _phaseBeforeSignIn = _phase;
    _phase = LoginPhase.signingIn;
    _message = null;
    notifyListeners();
    final GoogleAccount account;
    try {
      account = await _flow.signIn();
    } on GoogleSignInException catch (e) {
      _phase = _phaseBeforeSignIn;
      _message = e.message;
      notifyListeners();
      return;
    } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);
      _phase = _phaseBeforeSignIn;
      _message = tr('Google 登录失败, 请重试');
      notifyListeners();
      return;
    }
    final LoginIdentity identity = LoginIdentity.fromGoogleAccount(account, _clock());
    try {
      // 写进该账号自己的条目并切活跃档案; 之前账号的身份记录
      // 与数据目录原样保留, 切回去还在。skipped 提交后才清,
      // 清失败残留无害 (restore 以指针为准)。
      await _serialized(() async {
        await _persistIdentity(identity);
        try {
          await _storage.delete(keySkipped);
        } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);}
      });
    } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);
      // F4a: 保存失败不翻会话。持久化指针仍指向旧账号, 内存
      // 就保留旧档案/旧阶段, 不能让新账号会话写进新目录而
      // 重启后静默回到旧账号、数据成孤儿。
      _phase = _phaseBeforeSignIn;
      _message = tr('登录状态保存失败, 已保留原账号, 请重试');
      notifyListeners();
      return;
    }
    _sessionGeneration++;
    _identity = identity;
    _phase = LoginPhase.signedIn;
    notifyListeners();
    unawaited(_backfillAvatar(identity));
    unawaited(syncIdentity());
  }

  /// 进行中的登录: 关闭本机回调, signInWithGoogle 以"已取消"回到原状态。
  void cancelSignIn() {
    if (_phase == LoginPhase.signingIn) _flow.cancel();
  }

  /// "跳过, 先本地使用": 内嵌 Hub 本地模式不需要登录; 记住选择, 下次不再弹登录页。
  Future<void> skip() => _serialized(_skip);

  Future<void> _skip() async {
    if (_phase != LoginPhase.needsChoice) return;
    try {
      await _storage.write(keySkipped, '1');
      await _storage.write(keyActiveProfile, AccountProfileId.local.value);
    } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);
      // 记不住只是下次再问一次。
    }
    _sessionGeneration++;
    _activeProfile = AccountProfileId.local;
    _message = null;
    _phase = LoginPhase.localOnly;
    notifyListeners();
  }

  /// 本地模式下从设置里重新打开登录页。
  Future<void> openLoginPage() => _serialized(_openLoginPage);

  Future<void> _openLoginPage() async {
    if (_phase != LoginPhase.localOnly) return;
    try {
      await _storage.delete(keySkipped);
    } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);
      // 忽略: 只影响下次启动是否直接进主壳。
    }
    _message = null;
    _phase = LoginPhase.needsChoice;
    notifyListeners();
  }

  /// 退出登录: 只删当前账号的本地身份记录, 回到登录页; 其他
  /// 账号的身份记录与数据目录不动 (切回去仍可恢复会话)。
  /// Hub 上的绑定不随之解除 (绑定表示"这些订阅属于这个
  /// Google 账号", 与本机是否登录无关)。
  Future<void> signOut() => _serialized(_signOut);

  Future<void> _signOut() async {
    if (_phase != LoginPhase.signedIn) return;
    final AccountProfileId leaving = _activeProfile;
    // R2: 先把活跃指针写成 local 作为提交点。提交失败保留
    // 会话并报错, 不能内存已退出而重启复活。指针写 local 而
    // 不是删除: 后续清理失败残留的旧单键/记录也不会被
    // restore 当成旧版本升级认领复活。
    try {
      await _storage.write(keyActiveProfile, AccountProfileId.local.value);
    } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);
      _message = tr('退出登录失败, 已保留登录状态, 请重试');
      notifyListeners();
      return;
    }
    _sessionGeneration++;
    bool cleanupFailed = false;
    Future<void> bestEffort(Future<void> Function() op) async {
      try {
        await op();
      } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);
        cleanupFailed = true;
      }
    }

    if (!leaving.isLocal) {
      await bestEffort(() => _storage.delete(identityKeyFor(leaving)));
      _knownProfiles =
          _knownProfiles.where((AccountProfileId p) => p != leaving).toList();
      if (_knownProfiles.isEmpty) {
        await bestEffort(() => _storage.delete(keyKnownProfiles));
      } else {
        await bestEffort(
          () => _storage.write(
            keyKnownProfiles,
            jsonEncode(
                _knownProfiles.map((AccountProfileId p) => p.value).toList()),
          ),
        );
      }
    }
    await bestEffort(() => _storage.delete(keyIdentity));
    await bestEffort(() => _storage.delete(keySkipped));
    _activeProfile = AccountProfileId.local;
    _identity = null;
    _message =
        cleanupFailed ? tr('已退出登录, 但本地记录未能清除') : null;
    _phase = LoginPhase.needsChoice;
    notifyListeners();
  }

  /// 已登录时把身份交给 onIdentityReady (登录成功后、以及启动后 Hub 就绪时各一次)。
  /// 钩子出错只吞掉: 绑定是尽力而为, 不能把用户踢出登录态。
  Future<void> syncIdentity() async {
    final LoginIdentity? identity = _identity;
    final LoginIdentityHook? hook = onIdentityReady;
    if (!isSignedIn || identity == null || hook == null) return;
    try {
      await hook(identity);
    } catch (_swE, _swSt) { logSwallowed('login_controller.dart', _swE, _swSt);
      // 尽力而为。
    }
  }
}
