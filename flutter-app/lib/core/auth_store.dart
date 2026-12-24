import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'config.dart';
import 'embedded_hub.dart';
import 'app_log.dart';

final Provider<AuthStore> authStoreProvider = Provider<AuthStore>(
  (ref) => AuthStore(embeddedHub: embeddedHub),
);

/// Last-known-good remote connection snapshot (NO secret): mode + hub
/// url + tenant id. Persisted in secure storage AND mirrored to
/// %APPDATA%\Octopus\hub-connection.json so an app update that loses
/// or cannot read secure storage can still prove the user was on a
/// remote Hub and offer one-click restore instead of silently
/// falling back to an empty embedded Hub (2026-12-22 incident).
class HubConnectionSnapshot {
  const HubConnectionSnapshot({required this.mode, this.hubUrl, this.tenantId, this.savedAt});
  final HubMode mode;
  final String? hubUrl;
  final String? tenantId;
  final String? savedAt;
  bool get isRemote => mode == HubMode.remote;
  Map<String, Object?> toJson() => <String, Object?>{
        'v': 1, 'mode': mode.name, 'hub_url': hubUrl,
        'tenant_id': tenantId, 'saved_at': savedAt,
      };
  String encode() => jsonEncode(toJson());
  static HubConnectionSnapshot? tryDecode(String? raw) {
    if (raw == null || raw.trim().isEmpty) return null;
    try {
      final Object? d = jsonDecode(raw);
      if (d is! Map) return null;
      final HubMode? m = parseHubMode(d['mode'] as String?);
      if (m == null) return null;
      return HubConnectionSnapshot(
        mode: m,
        hubUrl: (d['hub_url'] as String?)?.trim(),
        tenantId: (d['tenant_id'] as String?)?.trim(),
        savedAt: d['saved_at'] as String?,
      );
    } catch (_swE, _swSt) { logSwallowed('auth_store.dart', _swE, _swSt); return null; }
  }
}

/// Startup mode resolution. [configLost] = evidence says remote but
/// secure config is missing/corrupt/unreadable: caller must show
/// recovery, never silently start embedded, never persist a guess.
class HubModeResolution {
  const HubModeResolution({required this.mode, required this.configLost,
      required this.confident, this.snapshot, this.storageError = false});
  final HubMode mode;
  final bool configLost;
  final bool confident; // safe to persist mode
  final HubConnectionSnapshot? snapshot;
  final bool storageError;
}

/// 租户凭据与 Hub 地址的唯一读取入口 (ApiClient / EventStream 每次请求现读)。
///
/// 两种连接方式 (hub_mode):
/// - 内嵌 (默认): 地址 / 密钥 / 租户 ID 来自本机内置 Hub, 只在内存里,
///   不写安全存储, 也不回落到安全存储里的远程凭据。
/// - 远程 (高级设置): 沿用原来的安全存储 (tenant_key / hub_url / tenant_id)。
class AuthStore {
  AuthStore({FlutterSecureStorage? storage, EmbeddedHubController? embeddedHub,
      String? mirrorFilePath, Map<String, String>? environment,
      bool embeddedDisabled = kEmbeddedHubDisabled})
      : _storage = storage ?? const FlutterSecureStorage(),
        _embedded = embeddedHub,
        _embeddedDisabled = embeddedDisabled,
        _mirrorFilePath = mirrorFilePath ?? _defaultMirrorPath(environment);

  final bool _embeddedDisabled;

  static String? _defaultMirrorPath(Map<String, String>? environment) {
    final String? appData =
        (environment ?? Platform.environment)['APPDATA']?.trim();
    if (appData == null || appData.isEmpty) return null;
    return appData + r'\Octopus\hub-connection.json';
  }

  final String? _mirrorFilePath;

  final FlutterSecureStorage _storage;

  /// 为空 = 只有远程模式 (测试里直接 new AuthStore() 的情形)。
  final EmbeddedHubController? _embedded;

  static const String _keyTenantKey = 'tenant_key';
  static const String _keyHubUrl = 'hub_url';
  static const String _keyTenantId = 'tenant_id';
  static const String _keyHubMode = 'hub_mode';
  static const String _keySnapshot = 'hub_connection_snapshot_v1';

  bool get _isEmbedded => _embedded?.mode == HubMode.embedded;

  /// 远程模式下连接码直连远程 Hub, 不需要本机隧道。
  bool get isRemote => !_isEmbedded;

  Future<String?> readTenantKey() async {
    if (_isEmbedded) return _embedded!.credentials?.tenantKey;
    return _storage.read(key: _keyTenantKey);
  }

  Future<String?> readTenantId() async {
    if (_isEmbedded) return _embedded!.credentials?.tenantId;
    return _storage.read(key: _keyTenantId);
  }

  Future<String> readHubUrl() async {
    if (_isEmbedded) {
      // F1 fail-closed: 档案不一致 / 切换中 / 未就绪时凭据为
      // null, 地址也给空, 不回落到默认 127.0.0.1:8000 ——
      // 那里可能正跑着上一个账号的 Hub, 新账号流量不能去。
      return _embedded!.credentials?.hubUrl ?? '';
    }
    final String? value = await _storage.read(key: _keyHubUrl);
    return (value == null || value.trim().isEmpty)
        ? AppConfig.defaultHubUrl
        : value;
  }

  Future<HubConnectionSnapshot?> _readMirror() async {
    final String? path = _mirrorFilePath;
    if (path == null) return null;
    try {
      final File f = File(path);
      if (!await f.exists()) return null;
      return HubConnectionSnapshot.tryDecode(await f.readAsString());
    } catch (_swE, _swSt) { logSwallowed('auth_store.dart', _swE, _swSt); return null; }
  }

  Future<void> _writeSnapshot(HubConnectionSnapshot snap) async {
    try { await _storage.write(key: _keySnapshot, value: snap.encode()); }
    catch (_swE, _swSt) { logSwallowed('auth_store.dart', _swE, _swSt); /* mirror below is the cross-update copy */ }
    final String? path = _mirrorFilePath;
    if (path == null) return;
    try {
      final File f = File(path);
      await f.parent.create(recursive: true);
      final File tmp = File('$path.tmp');
      await tmp.writeAsString(snap.encode(), flush: true);
      await tmp.rename(path);
    } catch (_swE, _swSt) { logSwallowed('auth_store.dart', _swE, _swSt); /* best effort; secure snapshot remains */ }
  }

  Future<void> _snapshotCurrent(HubMode mode) async {
    String? url; String? tenantId;
    if (mode == HubMode.remote) {
      try {
        url = await _storage.read(key: _keyHubUrl);
        tenantId = await _storage.read(key: _keyTenantId);
      } catch (_swE, _swSt) { logSwallowed('auth_store.dart', _swE, _swSt); /* keep nulls; mode alone still proves remote */ }
    }
    // Embedded snapshot carries no remote url/tenant: residual
    // remote credentials must not resurrect remote evidence
    // after an explicit switch to embedded (B-1).
    await _writeSnapshot(HubConnectionSnapshot(
      mode: mode, hubUrl: url, tenantId: tenantId,
      savedAt: DateTime.now().toUtc().toIso8601String(),
    ));
  }

  /// Startup resolution (root fix 2026-12-22, default-cloud
  /// 2026-12-23): any evidence of a remote Hub (saved mode,
  /// snapshot/mirror, non-loopback url) keeps remote;
  /// missing/corrupt/unreadable secure config is configLost, NOT
  /// a silent embedded fallback. A truly fresh install (no
  /// evidence at all) resolves remote cloud; only explicit
  /// embedded choice / legacy loopback evidence stays embedded,
  /// and under the public-build kill switch even that resolves
  /// remote + configLost (recovery), never starts embedded.
  Future<HubModeResolution> resolveHubMode() async {
    final HubConnectionSnapshot? mirror = await _readMirror();
    String? rawMode; String? key; String? url; String? tenantId;
    HubConnectionSnapshot? snap;
    bool storageError = false;
    try {
      rawMode = await _storage.read(key: _keyHubMode);
      key = await _storage.read(key: _keyTenantKey);
      url = await _storage.read(key: _keyHubUrl);
      tenantId = await _storage.read(key: _keyTenantId);
      snap = HubConnectionSnapshot.tryDecode(
          await _storage.read(key: _keySnapshot)) ?? mirror;
    } catch (_swE, _swSt) { logSwallowed('auth_store.dart', _swE, _swSt);
      storageError = true;
      snap = mirror;
    }
    final HubMode? saved = parseHubMode(rawMode);
    // B-1: an explicit embedded choice wins over residual remote
    // url/key/tenant/snapshot left in storage. Otherwise switching
    // to embedded loops forever into configLost recovery.
    if (saved == HubMode.embedded && !storageError) {
      if (_embeddedDisabled) {
        return HubModeResolution(mode: HubMode.remote, configLost: true,
            confident: false, snapshot: snap);
      }
      return HubModeResolution(mode: HubMode.embedded, configLost: false,
          confident: true, snapshot: snap);
    }
    if (saved == null && snap != null && !snap.isRemote) {
      // Latest snapshot says embedded (mode key lost/corrupt, or
      // storage unreadable but mirror survives): explicit choice.
      if (_embeddedDisabled) {
        return HubModeResolution(mode: HubMode.remote, configLost: true,
            confident: false, snapshot: snap, storageError: storageError);
      }
      return HubModeResolution(mode: HubMode.embedded, configLost: false,
          confident: !storageError, snapshot: snap,
          storageError: storageError);
    }
    bool nonEmpty(String? v) => v != null && v.trim().isNotEmpty;
    // Legacy loopback key+url =存量本地用户证据, 非远程残留:
    // 保持内嵌 (公开版关停时转远程恢复)。
    final bool legacyLoopback = nonEmpty(key) && nonEmpty(url) &&
        isLoopbackHubUrl(url) &&
        saved == null && !(snap?.isRemote ?? false);
    if (legacyLoopback) {
      if (_embeddedDisabled) {
        return HubModeResolution(mode: HubMode.remote, configLost: true,
            confident: false, snapshot: snap, storageError: storageError);
      }
      return HubModeResolution(mode: HubMode.embedded, configLost: false,
          confident: !storageError, snapshot: snap,
          storageError: storageError);
    }
    // B-2: a lone residual key or tenant id is remote evidence;
    // it must not silently resolve embedded and persist a guess.
    final bool remoteEvidence = saved == HubMode.remote ||
        (snap?.isRemote ?? false) ||
        nonEmpty(key) || nonEmpty(tenantId) ||
        (url != null && url.trim().isNotEmpty && !isLoopbackHubUrl(url));
    if (remoteEvidence) {
      final bool complete = saved == HubMode.remote &&
          key != null && key.trim().isNotEmpty &&
          url != null && url.trim().isNotEmpty && !isLoopbackHubUrl(url);
      return HubModeResolution(
        mode: HubMode.remote, configLost: !complete,
        confident: complete, snapshot: snap, storageError: storageError,
      );
    }
    if (storageError) {
      // Cannot prove fresh install: recovery, not embedded guess.
      return HubModeResolution(mode: HubMode.remote, configLost: true,
          confident: false, snapshot: snap, storageError: true);
    }
    // No evidence at all: fresh install defaults to cloud.
    final HubMode initial = decideInitialHubMode(
        savedTenantKey: key, savedHubUrl: url,
        embeddedDisabled: _embeddedDisabled);
    return HubModeResolution(mode: initial, configLost: false,
        confident: true, snapshot: snap);
  }

  /// One-click restore from snapshot/mirror: rewrites mode + url +
  /// tenant id into secure storage. Returns true when a tenant key
  /// is still present (fully restored); false = user must re-enter
  /// the key in the remote form (url prefilled from snapshot).
  Future<bool> restoreFromSnapshot() async {
    HubConnectionSnapshot? snap = await _readMirror();
    try {
      snap = HubConnectionSnapshot.tryDecode(
              await _storage.read(key: _keySnapshot)) ?? snap;
    } catch (_swE, _swSt) { logSwallowed('auth_store.dart', _swE, _swSt); /* mirror only */ }
    if (snap == null || !snap.isRemote) return false;
    if (snap.hubUrl != null && snap.hubUrl!.isNotEmpty) {
      await _storage.write(key: _keyHubUrl, value: snap.hubUrl);
    }
    if (snap.tenantId != null && snap.tenantId!.isNotEmpty) {
      await _storage.write(key: _keyTenantId, value: snap.tenantId);
    }
    await _storage.write(key: _keyHubMode, value: HubMode.remote.name);
    _embedded?.mode = HubMode.remote;
    final String? key = await _storage.read(key: _keyTenantKey);
    return key != null && key.trim().isNotEmpty;
  }

  /// 已保存的连接方式 (compat wrapper over resolveHubMode).
  Future<HubMode> readHubMode() async => (await resolveHubMode()).mode;

  Future<void> setHubMode(HubMode mode) async {
    _embedded?.mode = mode;
    await _storage.write(key: _keyHubMode, value: mode.name);
    await _snapshotCurrent(mode);
  }

  /// Raw remote credentials, for save-failure rollback (never log).
  Future<({String? key, String? url, String? tenantId})>
      readRawRemoteCredentials() async => (
            key: await _storage.read(key: _keyTenantKey),
            url: await _storage.read(key: _keyHubUrl),
            tenantId: await _storage.read(key: _keyTenantId),
          );

  /// 远程 Hub 凭据 (高级设置里的"连接远程 Hub"表单)。
  Future<void> saveCredentials({
    required String tenantKey,
    required String hubUrl,
    String? tenantId,
  }) async {
    await _storage.write(key: _keyTenantKey, value: tenantKey);
    await _storage.write(key: _keyHubUrl, value: hubUrl);
    if (tenantId != null && tenantId.isNotEmpty) {
      await _storage.write(key: _keyTenantId, value: tenantId);
    } else {
      await _storage.delete(key: _keyTenantId);
    }
    await _writeSnapshot(HubConnectionSnapshot(
      mode: HubMode.remote, hubUrl: hubUrl, tenantId: tenantId,
      savedAt: DateTime.now().toUtc().toIso8601String(),
    ));
  }

  /// 连接码里写的 Hub 地址: 远程模式用远程 Hub 地址 (队员直连云端,
  /// 不经本机隧道); 内嵌模式用隧道地址。远程地址为空返回 null。
  Future<String?> connectHubUrl(String? tunnelUrl) async {
    if (!_isEmbedded) {
      final String url = await readHubUrl();
      return url.trim().isEmpty ? null : url;
    }
    return tunnelUrl;
  }

  /// 是否已存在可用凭据。
  Future<bool> hasCredentials() async {
    final String? tenantKey = await readTenantKey();
    return tenantKey != null && tenantKey.trim().isNotEmpty;
  }

  /// SSE 续传游标的存储键 (F4): 键里带 hub 地址与租户身份的哈希,
  /// 换 Hub / 换租户 / 换账号时游标互不串扰; 哈希只进键名,
  /// 租户密钥原文不落盘。tenantIdentity 传 tenantId, 没有时传
  /// tenantKey (只取哈希)。hub 地址先规范化 (去尾斜杠、host 小写),
  /// 同一 Hub 的等价写法命中同一游标。
  static String eventCursorStorageKey({
    required String hubUrl,
    required String tenantIdentity,
  }) {
    String normalized = hubUrl.trim();
    final Uri? uri = Uri.tryParse(normalized);
    if (uri != null && uri.host.isNotEmpty) {
      normalized = uri
          .replace(
            scheme: uri.scheme.toLowerCase(),
            host: uri.host.toLowerCase(),
            path: uri.path.replaceAll(RegExp(r'/+$'), ''),
          )
          .toString();
    } else {
      normalized = normalized.replaceAll(RegExp(r'/+$'), '');
    }
    final String digest =
        sha256.convert(utf8.encode('$normalized|$tenantIdentity')).toString();
    return 'sse_cursor_v1_${digest.substring(0, 24)}';
  }

  /// 读持久化的 SSE 续传游标; 没存过 / 存坏了返回 null (从头连,
  /// 页面靠 REST 快照兜底, 服务端对过期游标发 resync)。
  Future<int?> readEventCursor(String storageKey) async {
    try {
      // 安全存储挂住 (平台通道无响应) 不能拖死 SSE 首连: 超时按
      // 没存过处理, 页面靠 REST 快照兜底。
      final String? raw = await _storage
          .read(key: storageKey)
          .timeout(const Duration(seconds: 3));
      final int? value = raw == null ? null : int.tryParse(raw.trim());
      return (value == null || value < 0) ? null : value;
    } catch (_swE, _swSt) { logSwallowed('auth_store.dart', _swE, _swSt);
      return null;
    }
  }

  /// 写持久化的 SSE 续传游标 (与凭据同一安全存储机制)。
  Future<void> writeEventCursor(String storageKey, int seq) async {
    try {
      await _storage
          .write(key: storageKey, value: seq.toString())
          .timeout(const Duration(seconds: 3));
    } catch (_swE, _swSt) { logSwallowed('auth_store.dart', _swE, _swSt);
      // 写失败只丢这次游标: 下次启动 since 偏旧, 服务端回放补齐,
      // 重复事件页面按 REST 刷新消化, 不炸流。
    }
  }

  /// 清除所有已保存的远程凭据与 Hub 地址 (不动连接方式, 不影响内嵌 Hub)。
  Future<void> clear() async {
    await _storage.delete(key: _keyTenantKey);
    await _storage.delete(key: _keyHubUrl);
    await _storage.delete(key: _keyTenantId);
    await _storage.delete(key: _keySnapshot);
    final String? path = _mirrorFilePath;
    if (path != null) {
      try { await File(path).delete(); } catch (_swE, _swSt) { logSwallowed('auth_store.dart', _swE, _swSt); /* already gone */ }
    }
  }
}
