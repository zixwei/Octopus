import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'account_profile.dart';
import 'google_oauth.dart';
import 'l10n.dart';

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

  Uint8List? get avatarBytes {
    if (avatarBytesBase64.isEmpty) return null;
    try {
      return base64Decode(avatarBytesBase64);
    } on FormatException {
      return null;
    }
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

  @override
  Future<String?> read(String key) async {
    if (fail) throw StateError('storage unavailable');
    return values[key];
  }

  @override
  Future<void> write(String key, String value) async {
    if (fail) throw StateError('storage unavailable');
    values[key] = value;
  }

  @override
  Future<void> delete(String key) async {
    if (fail) throw StateError('storage unavailable');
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

  /// 由 App 注入 (main.dart): 把登录身份绑到成员订阅。失败不影响登录状态。
  LoginIdentityHook? onIdentityReady;

  LoginPhase get phase => _phase;
  LoginIdentity? get identity => _identity;

  /// 当前活跃账号档案 (数据目录隔离的依据, 见 account_profile.dart)。
  AccountProfileId get activeProfile => _activeProfile;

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

  /// 把身份写进它自己账号的条目 + 活跃指针 + 已知清单, 并双写
  /// 旧版单键 (降级兼容)。任一步失败向上抛, 调用方决定提示。
  Future<void> _persistIdentity(LoginIdentity identity) async {
    final AccountProfileId? profile = profileOf(identity);
    final String raw = jsonEncode(identity.toJson());
    if (profile != null) {
      await _storage.write(identityKeyFor(profile), raw);
      await _storage.write(keyActiveProfile, profile.value);
      _activeProfile = profile;
      _knownProfiles = <AccountProfileId>[
        profile,
        ..._knownProfiles.where((AccountProfileId p) => p != profile),
      ];
      await _storage.write(
        keyKnownProfiles,
        jsonEncode(_knownProfiles.map((AccountProfileId p) => p.value).toList()),
      );
    }
    await _storage.write(keyIdentity, raw);
  }

  Future<List<AccountProfileId>> _readKnownProfiles() async {
    try {
      final String? raw = await _storage.read(keyKnownProfiles);
      final dynamic decoded = raw == null ? null : jsonDecode(raw);
      if (decoded is! List) return <AccountProfileId>[];
      final List<AccountProfileId> out = <AccountProfileId>[];
      for (final dynamic item in decoded) {
        final AccountProfileId? p =
            item is String ? AccountProfileId.tryParse(item) : null;
        if (p != null && !p.isLocal && !out.contains(p)) out.add(p);
      }
      return out;
    } catch (_) {
      return <AccountProfileId>[];
    }
  }

  Future<void> restore() async {
    try {
      _configured = await _flow.isConfigured();
    } catch (_) {
      _configured = false;
    }
    LoginPhase next = LoginPhase.needsChoice;
    LoginIdentity? identity;
    try {
      _knownProfiles = await _readKnownProfiles();
      // 优先按活跃档案读它自己的身份条目; 没有指针 (旧版本
      // 升级) 时读旧版单键并认领成该账号的档案记录。
      final AccountProfileId? active =
          AccountProfileId.tryParse(await _storage.read(keyActiveProfile));
      if (active != null && !active.isLocal) {
        identity = LoginIdentity.tryParse(
            await _storage.read(identityKeyFor(active)));
        if (identity != null && profileOf(identity) == active) {
          _activeProfile = active;
        } else {
          identity = null; // 指针与记录对不上: 不串用别人的身份。
        }
      }
      if (identity == null && active == null) {
        // 只有从没写过活跃指针 (旧版本升级) 才认领旧版单键;
        // 指针明确是 local 时不复活旧身份。
        identity = LoginIdentity.tryParse(await _storage.read(keyIdentity));
        if (identity != null) {
          final AccountProfileId? profile = profileOf(identity);
          if (profile != null) {
            _activeProfile = profile;
            try {
              await _persistIdentity(identity);
            } catch (_) {
              // 认领写不进去不影响本次登录态, 下次启动再认领。
            }
          }
        }
      }
      if (identity != null) {
        next = LoginPhase.signedIn;
      } else if (await _storage.read(keySkipped) == '1') {
        _activeProfile = AccountProfileId.local;
        next = LoginPhase.localOnly;
      } else {
        _activeProfile = AccountProfileId.local;
      }
    } catch (_) {
      // 安全存储不可用: 显示登录页, "跳过"仍可用 (只是不能记住)。
      identity = null;
      _activeProfile = AccountProfileId.local;
      next = LoginPhase.needsChoice;
    }
    _identity = identity;
    _phase = next;
    notifyListeners();
    if (identity != null) unawaited(_backfillAvatar(identity));
  }

  /// 切到本机已登录过的另一个账号 (或 local): 读该账号自己的
  /// 身份记录恢复会话, 不连 Google, 不动其他账号的记录与数据
  /// 目录。目标账号没有可用记录时返回 false, 状态不变。
  /// 切完 App 监听 activeProfile 变化去换 Hub 数据目录。
  Future<bool> switchAccount(AccountProfileId target) async {
    if (_phase == LoginPhase.signingIn || _phase == LoginPhase.restoring) {
      return false;
    }
    if (target == _activeProfile &&
        (_phase == LoginPhase.signedIn || _phase == LoginPhase.localOnly)) {
      return true;
    }
    try {
      if (target.isLocal) {
        await _storage.write(keyActiveProfile, target.value);
        await _storage.write(keySkipped, '1');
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
      await _persistIdentity(identity);
      await _storage.delete(keySkipped);
      _identity = identity;
      _message = null;
      _phase = LoginPhase.signedIn;
      notifyListeners();
      unawaited(_backfillAvatar(identity));
      unawaited(syncIdentity());
      return true;
    } catch (_) {
      return false;
    }
  }

  /// 有头像 URL 但还没本地缓存时抓一次存下 (旧版本登录的身份、或上次
  /// 没抓到)。尽力而为: 失败就继续字母/URL 显示, 下次启动再试。
  Future<void> _backfillAvatar(LoginIdentity identity) async {
    if (identity.avatarUrl.isEmpty || identity.avatarBytesBase64.isNotEmpty) {
      return;
    }
    final Uint8List? bytes = await _avatarFetcher(identity.avatarUrl);
    if (bytes == null || bytes.isEmpty || bytes.length > kMaxAvatarBytes) {
      return;
    }
    final LoginIdentity? current = _identity;
    if (current == null || current.accountRefHash != identity.accountRefHash) {
      return;
    }
    final LoginIdentity updated = current.withAvatarBytes(bytes);
    _identity = updated;
    notifyListeners();
    try {
      await _persistIdentity(updated);
    } catch (_) {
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
    } catch (_) {
      _phase = _phaseBeforeSignIn;
      _message = tr('Google 登录失败, 请重试');
      notifyListeners();
      return;
    }
    final LoginIdentity identity = LoginIdentity.fromGoogleAccount(account, _clock());
    try {
      // 写进该账号自己的条目并切活跃档案; 之前账号的身份记录
      // 与数据目录原样保留, 切回去还在。
      await _persistIdentity(identity);
      await _storage.delete(keySkipped);
    } catch (_) {
      _message = tr('已登录, 但无法保存登录状态, 下次启动需要重新登录');
      final AccountProfileId? profile = profileOf(identity);
      if (profile != null) _activeProfile = profile;
    }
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
  Future<void> skip() async {
    if (_phase != LoginPhase.needsChoice) return;
    try {
      await _storage.write(keySkipped, '1');
      await _storage.write(keyActiveProfile, AccountProfileId.local.value);
    } catch (_) {
      // 记不住只是下次再问一次。
    }
    _activeProfile = AccountProfileId.local;
    _message = null;
    _phase = LoginPhase.localOnly;
    notifyListeners();
  }

  /// 本地模式下从设置里重新打开登录页。
  Future<void> openLoginPage() async {
    if (_phase != LoginPhase.localOnly) return;
    try {
      await _storage.delete(keySkipped);
    } catch (_) {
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
  Future<void> signOut() async {
    if (_phase != LoginPhase.signedIn) return;
    String? message;
    final AccountProfileId leaving = _activeProfile;
    try {
      if (!leaving.isLocal) {
        await _storage.delete(identityKeyFor(leaving));
        _knownProfiles = _knownProfiles
            .where((AccountProfileId p) => p != leaving)
            .toList();
        if (_knownProfiles.isEmpty) {
          await _storage.delete(keyKnownProfiles);
        } else {
          await _storage.write(
            keyKnownProfiles,
            jsonEncode(
                _knownProfiles.map((AccountProfileId p) => p.value).toList()),
          );
        }
      }
      await _storage.delete(keyIdentity);
      await _storage.delete(keySkipped);
      // 删活跃指针而不是写 local: 下次启动按未登录处理,
      // 活跃档案默认回 local, Hub 数据目录随之切走。
      await _storage.delete(keyActiveProfile);
    } catch (_) {
      message = tr('已退出登录, 但本地记录未能清除');
    }
    _activeProfile = AccountProfileId.local;
    _identity = null;
    _message = message;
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
    } catch (_) {
      // 尽力而为。
    }
  }
}
