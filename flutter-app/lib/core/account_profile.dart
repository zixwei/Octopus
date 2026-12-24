import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'app_log.dart';

/// Windows 多账号隔离 (借鉴思路, 独立实现): 每个账号一份独立的
/// 数据目录, 形如 WebView2 给每个账号单独的 UserDataFolder ——
/// 会话 / Cookie / 缓存 / 本地 Hub 数据互不串台, 切账号就是切目录,
/// 不靠在同一份存储里按字段过滤。
///
/// 布局 (%APPDATA% 下):
///   Octopus\accounts\<profile-id>\hub\       该账号的内嵌 Hub 数据
///   Octopus\accounts\<profile-id>\webview2\  该账号的 WebView2
///                                            UserDataFolder (预留)
///   Octopus\accounts\<profile-id>\session\   该账号的会话文件
///   Octopus\accounts\<profile-id>\cache\     该账号的缓存
///   Octopus\accounts\<profile-id>\logs\      该账号的日志
///
/// profile-id 只由账号身份的哈希派生, 不含邮箱 / sub 原文; 本地
/// (跳过登录) 模式固定为 `local`。旧版本单账号数据仍在
/// %APPDATA%\Octopus\hub, 未指定 profile 时行为不变 (见
/// EmbeddedHubPaths.resolve), 不做静默迁移, 免得把 A 账号的数据
/// 搬进 B 账号目录。

/// 账号档案 ID: `local` 或 `acct-<16 位小写十六进制>`。
///
/// 构造即校验: 任何含路径分隔符 / `..` / 空白的值都进不来,
/// 从源头杜绝目录穿越 (profile-id 会直接拼进文件路径)。
@immutable
class AccountProfileId {
  const AccountProfileId._(this.value);

  /// 跳过登录的本地模式档案。
  static const AccountProfileId local = AccountProfileId._('local');

  static final RegExp _pattern = RegExp(r'^(local|acct-[0-9a-f]{16})$');

  final String value;

  bool get isLocal => value == 'local';

  /// 该账号的安全存储键前缀 (与 AccountDataLayout 同口径)。
  String get storageKeyPrefix => 'acct.$value.';

  /// 给安全存储键加账号前缀; 键名校验同 AccountDataLayout.scopedKey。
  String scopedKey(String name) {
    if (!RegExp(r'^[A-Za-z0-9][A-Za-z0-9._-]*$').hasMatch(name)) {
      throw ArgumentError.value(name, 'name', 'invalid storage key name');
    }
    return '$storageKeyPrefix$name';
  }

  /// 由登录身份派生: SHA-256(vendor|accountRefHash) 前 16 位。
  /// accountRefHash 本身已是 SHA-256(sub), 这里再哈希一次是为
  /// 了让目录名与 Hub 侧的 account_ref_hash 不可直接对照。
  /// 输入不合法 (空 vendor / 非 64 位十六进制 hash) 返回 null,
  /// 调用方按未登录 / 本地模式处理, 不猜。
  static AccountProfileId? fromIdentity({
    required String vendor,
    required String accountRefHash,
  }) {
    final String v = vendor.trim().toLowerCase();
    final String h = accountRefHash.trim().toLowerCase();
    if (v.isEmpty || !RegExp(r'^[0-9a-f]{64}$').hasMatch(h)) return null;
    final String digest =
        sha256.convert(utf8.encode('$v|$h')).toString();
    return AccountProfileId._('acct-${digest.substring(0, 16)}');
  }

  /// 解析持久化的 profile-id; 不合法返回 null (按无档案处理)。
  static AccountProfileId? tryParse(String? raw) {
    final String value = (raw ?? '').trim();
    if (!_pattern.hasMatch(value)) return null;
    return value == 'local' ? local : AccountProfileId._(value);
  }

  @override
  bool operator ==(Object other) =>
      other is AccountProfileId && other.value == value;

  @override
  int get hashCode => value.hashCode;

  @override
  String toString() => value;
}

/// 一个账号档案在磁盘与安全存储里的全部落点。纯路径计算,
/// 不碰文件系统 (建目录走 [ensureDirectories])。
@immutable
class AccountDataLayout {
  const AccountDataLayout({required this.appDataDir, required this.profile});

  /// %APPDATA% (Windows) 或等价的应用数据根目录, 不带尾分隔符。
  final String appDataDir;
  final AccountProfileId profile;

  String get rootDir => '$appDataDir\\Octopus\\accounts\\${profile.value}';

  /// 该账号内嵌 Hub 的数据目录 (密钥 / 数据库 / 日志 / hub.json)。
  String get hubDataDir => '$rootDir\\hub';

  /// 该账号 WebView2 的 UserDataFolder: 内嵌网页登录时把这个
  /// 路径传给 WebView2 环境, Cookie / localStorage 按账号隔离。
  String get webViewUserDataDir => '$rootDir\\webview2';

  String get sessionDir => '$rootDir\\session';
  String get cacheDir => '$rootDir\\cache';
  String get logsDir => '$rootDir\\logs';

  List<String> get allDirs => <String>[
        rootDir,
        hubDataDir,
        webViewUserDataDir,
        sessionDir,
        cacheDir,
        logsDir,
      ];

  /// 安全存储键前缀: 同一安全存储里按账号分键, 切账号读不到
  /// 另一个账号的会话 / 凭据条目。
  String get storageKeyPrefix => profile.storageKeyPrefix;

  /// 给安全存储键加账号前缀。键名只允许字母数字与 `._-`,
  /// 防止键名本身带进分隔符污染其他账号的命名空间。
  String scopedKey(String name) => profile.scopedKey(name);

  /// 建齐该账号的目录 (幂等)。separator 只给测试用: CI 在
  /// Linux 上跑, Windows 路径的反斜杠在 POSIX 上是普通字符,
  /// 测试传 '/' 验证真实建目录行为。
  ///
  /// F2 fail-closed: 从 Octopus\accounts 到该账号每个子目录逐
  /// 组件检查, 任一组件是符号链接 / junction 就抛 [StateError]
  /// 拒绝建目录, 不跟随链接把一个账号的目录重定向进另一个
  /// 账号 (或 accounts 根之外)。建完再查一次, 防检查与创建
  /// 之间被换成链接。
  Future<void> ensureDirectories({String separator = '\\'}) async {
    if (appDataDir.trim().isEmpty || appDataDir.contains('\x00')) {
      throw StateError('invalid appDataDir');
    }
    String fix(String path) =>
        separator == '\\' ? path : path.replaceAll('\\', separator);
    final List<String> chain = _octopusChain(
      appDataDir,
      <String>['accounts', profile.value],
      separator,
    );
    for (final String dir in allDirs) {
      final String path = fix(dir);
      await _assertNoLinkComponents(<String>[...chain, path]);
      await Directory(path).create(recursive: true);
      await _assertNoLinkComponents(<String>[...chain, path]);
    }
  }

  @override
  bool operator ==(Object other) =>
      other is AccountDataLayout &&
      other.appDataDir == appDataDir &&
      other.profile == profile;

  @override
  int get hashCode => Object.hash(appDataDir, profile);
}

/// 旧版单账号 Hub 数据目录 (%APPDATA%\Octopus\hub)。
String legacyHubDataDir(String appDataDir) => '$appDataDir\\Octopus\\hub';

/// 从 %APPDATA%\Octopus 起逐组件拼出要检查的路径链 (含 Octopus
/// 本身)。appDataDir 之上的组件是系统目录 (APPDATA 本身可能被
/// 系统重定向), 不在本检查范围内; Octopus 以下全是本应用的
/// 布局, 任一组件是链接都视为逃逸尝试。
List<String> _octopusChain(
  String appDataDir,
  List<String> suffix,
  String separator,
) {
  final List<String> out = <String>[];
  String current = '$appDataDir${separator}Octopus';
  out.add(current);
  for (final String part in suffix) {
    current = '$current$separator$part';
    out.add(current);
  }
  return out;
}

/// 路径链里任一已存在的组件是符号链接 / junction (Windows 上
/// Dart 以 link 类型报告 junction) 就抛 [StateError]。不存在的
/// 组件跳过 (创建方随后建真实目录并复查)。
Future<void> _assertNoLinkComponents(List<String> chain) async {
  for (final String path in chain) {
    final FileSystemEntityType type =
        await FileSystemEntity.type(path, followLinks: false);
    if (type == FileSystemEntityType.link) {
      throw StateError('refusing to follow link in account data path: $path');
    }
  }
}

/// 供 Hub 启动前检查任意数据目录路径链: 从路径里的 Octopus
/// 组件起逐组件查链接; 路径里没有 Octopus 组件 (开发/测试
/// 目录) 时只查目录本身。返回 true = 发现链接, 必须拒启。
Future<bool> hasLinkInOctopusChain(String dataDir) async {
  final String separator = dataDir.contains('\\') ? '\\' : '/';
  final List<String> parts = dataDir.split(separator);
  final int anchor = parts.lastIndexOf('Octopus');
  final List<String> chain = <String>[];
  if (anchor < 0) {
    chain.add(dataDir);
  } else {
    String current = parts.sublist(0, anchor + 1).join(separator);
    if (current.isEmpty) current = separator;
    chain.add(current);
    for (int i = anchor + 1; i < parts.length; i++) {
      if (parts[i].isEmpty) continue;
      current = '$current$separator${parts[i]}';
      chain.add(current);
    }
  }
  try {
    await _assertNoLinkComponents(chain);
    return false;
  } on StateError {
    return true;
  }
}

/// Hub 数据目录内部文件链接检查 (F2 补充): 目录链干净还不够,
/// hub-keys.env / fleet.db / hub.json / hub.lock / logs 任一是
/// 链接, 本账号 Hub 就会读/写到另一个账号的密钥、数据库或
/// 状态。返回 true = 发现链接, 必须拒启 (Python 启动器同样
/// 全目录扫描拒绝, 这里同口径递归扫, 免得接管已运行 Hub 时先读了
/// 链接指向的密钥/状态文件)。
Future<bool> hasLinkInHubInternalFiles(String dataDir) async {
  final String separator = dataDir.contains('\\') ? '\\' : '/';
  const List<String> internal = <String>[
    'hub-keys.env',
    'hub-keys.env.tmp',
    'hub.json',
    'hub.json.tmp',
    'hub.lock',
    'fleet.db',
    'fleet.db-wal',
    'fleet.db-shm',
    'fleet.db-journal',
    'logs',
  ];
  final List<String> chain = <String>[
    for (final String name in internal) '$dataDir$separator$name',
    '$dataDir${separator}logs${separator}hub.log',
    '$dataDir${separator}logs${separator}hub.log.1',
  ];
  try {
    await _assertNoLinkComponents(chain);
  } on StateError {
    return true;
  }
  // M-nested: 固定清单之外再全目录递归扫一遍 (与 Python 启动器
  // validate_no_internal_links 同口径), 嵌套链接同样拒绝;
  // followLinks: false 时链接目录只报 Link 本身, 不被跟随进去。
  try {
    final FileSystemEntityType type =
        await FileSystemEntity.type(dataDir, followLinks: false);
    if (type == FileSystemEntityType.link) return true;
    if (type != FileSystemEntityType.directory) return false;
    await for (final FileSystemEntity entity
        in Directory(dataDir).list(recursive: true, followLinks: false)) {
      if (entity is Link) return true;
    }
    return false;
  } on FileSystemException {
    return true; // 扫不完就不猜干净, fail-closed。
  }
}

/// 旧版数据归属标记文件 (%APPDATA%\Octopus\legacy-hub-owner):
/// 首次认领尝试时记录旧数据的属主档案, 之后不可重归属
/// (F1 deferred adoption: B 认领失败后退出到 local, 重试不能
/// 把 B 时期的数据搬进 local)。文件内容只有 profile-id。
String legacyHubOwnerFile(String appDataDir) =>
    '$appDataDir\\Octopus\\legacy-hub-owner';

/// 旧版数据认领结果:
/// - [ready]: 调用方可以在目标账号自己的目录启动 Hub (已搬移 /
///   无旧数据 / 目标已有数据 / 旧数据属于别的账号而原样保留,
///   本账号在自己目录全新启动不碰旧数据)。
/// - [deferred]: 不许启动 Hub (搬移失败 / 路径含链接 / 归属
///   标记损坏或写不进去)。调用方必须让 Hub 保持停机, 不能在
///   旧目录以新账号身份重启, 下次登录变化或手动重试再试。
enum LegacyAdoption { ready, deferred }

/// 只记录旧数据归属标记 (不搬移): 远程模式首启也要记, 免得
/// 之后第一个登录的账号把旧数据认领走。标记已存在时不覆盖
/// (首次记录不可重归属); 旧目录不存在时不记 (没有要归属的
/// 数据)。返回 false = 标记损坏 / 路径含链接 / 写失败,
/// 调用方应按 deferred 处理 (fail-closed)。
Future<bool> recordLegacyHubOwner({
  required String appDataDir,
  required AccountProfileId? owner,
  String separator = '\\',
}) async {
  String fix(String path) =>
      separator == '\\' ? path : path.replaceAll('\\', separator);
  try {
    await _assertNoLinkComponents(
      _octopusChain(appDataDir, <String>['hub'], separator),
    );
    if (!await Directory(fix(legacyHubDataDir(appDataDir))).exists()) {
      return true;
    }
    final AccountProfileId? recorded = await _readOrRecordOwner(
      appDataDir: appDataDir,
      owner: owner,
      separator: separator,
    );
    return recorded != null;
  } catch (_swE, _swSt) { logSwallowed('account_profile.dart', _swE, _swSt);
    return false;
  }
}

/// 读已有归属标记; 没有就以 [owner] 首次记录 (exclusive 创建,
/// 并发首次记录以先到者为准, 后到者读回先到者的记录)。
/// 标记内容不合法返回 null (fail-closed, 不猜属主)。
Future<AccountProfileId?> _readOrRecordOwner({
  required String appDataDir,
  required AccountProfileId? owner,
  required String separator,
}) async {
  String fix(String path) =>
      separator == '\\' ? path : path.replaceAll('\\', separator);
  final File marker = File(fix(legacyHubOwnerFile(appDataDir)));
  await _assertNoLinkComponents(<String>[
    ..._octopusChain(appDataDir, const <String>[], separator),
    marker.path,
  ]);
  if (await marker.exists()) {
    final String recorded = (await marker.readAsString()).trim();
    if (recorded.isNotEmpty) return AccountProfileId.tryParse(recorded);
    // 空标记 = 上次创建后崩溃未写完, 按未记录处理 (minor)。
    if (owner == null) return null;
    await marker.writeAsString(owner.value, flush: true);
    return owner;
  }
  // R1: 属主未知且无标记时不写标记, 调用方推迟认领。
  if (owner == null) return null;
  try {
    await marker.create(recursive: true, exclusive: true);
    await marker.writeAsString(owner.value, flush: true);
    return owner;
  } on FileSystemException {
    // 并发下别人先建了标记: 读回他的记录, 不覆盖。
    if (await marker.exists()) {
      return AccountProfileId.tryParse((await marker.readAsString()).trim());
    }
    rethrow;
  }
}

/// 首次启用多账号时, 把旧版单账号 Hub 数据整目录认领给属主
/// 账号: %APPDATA%\Octopus\hub -> accounts\<id>\hub。
///
/// [legacyOwner] 是调用方在启动时认定的旧数据属主 (旧版身份的
/// 档案, 没有旧身份时为 local); 首次认领尝试把它写进归属
/// 标记, 之后以标记为准, [legacyOwner] 再变也不重归属。
/// 当前账号不是属主时旧目录原样保留, 本账号在自己目录启动
/// ([LegacyAdoption.ready])。属主认领搬移失败 / 任一路径组件
/// 是链接 / 标记损坏时返回 [LegacyAdoption.deferred], 调用方
/// 必须让 Hub 停机, 不能在旧目录以当前身份重启写数据。
///
/// 调用前必须先停掉内嵌 Hub。separator 只给测试用 (见
/// AccountDataLayout.ensureDirectories)。
Future<LegacyAdoption> adoptLegacyHubDataDir({
  required String appDataDir,
  required AccountProfileId profile,
  AccountProfileId? legacyOwner,
  bool legacyOwnerUnknown = false,
  String separator = '\\',
}) async {
  String fix(String path) =>
      separator == '\\' ? path : path.replaceAll('\\', separator);
  final Directory legacy = Directory(fix(legacyHubDataDir(appDataDir)));
  final AccountDataLayout layout =
      AccountDataLayout(appDataDir: appDataDir, profile: profile);
  final Directory target = Directory(fix(layout.hubDataDir));
  try {
    // F2: 旧目录链与目标目录链逐组件查链接, 有链接一律拒。
    await _assertNoLinkComponents(
      _octopusChain(appDataDir, <String>['hub'], separator),
    );
    await _assertNoLinkComponents(
      _octopusChain(
        appDataDir,
        <String>['accounts', profile.value, 'hub'],
        separator,
      ),
    );
    if (await hasLinkInHubInternalFiles(target.path)) {
      return LegacyAdoption.deferred;
    }
    final FileSystemEntityType legacyType =
        await FileSystemEntity.type(legacy.path, followLinks: false);
    if (legacyType == FileSystemEntityType.notFound) {
      return LegacyAdoption.ready;
    }
    if (legacyType != FileSystemEntityType.directory) {
      return LegacyAdoption.deferred; // 旧路径不是目录: 不猜。
    }
    final AccountProfileId? owner = await _readOrRecordOwner(
      appDataDir: appDataDir,
      // R1: 属主未知时传 null: 有标记以标记为准, 无标记推迟
      // 且不写标记, 绝不默认当前账号/local 错归。
      owner: legacyOwnerUnknown ? null : (legacyOwner ?? profile),
      separator: separator,
    );
    if (owner == null) return LegacyAdoption.deferred; // 标记损坏。
    // F2 补充: 目标目录内部文件是链接时不启动; 属主认领时旧
    // 目录内部文件是链接也不搬移, 原样保留等人工移除。
    if (await hasLinkInHubInternalFiles(target.path) ||
        (owner == profile &&
            await hasLinkInHubInternalFiles(legacy.path))) {
      return LegacyAdoption.deferred;
    }
    if (owner != profile) {
      // 旧数据属于别的账号: 原样保留, 本账号在自己目录启动。
      return LegacyAdoption.ready;
    }
    if (await target.exists()) {
      final bool targetEmpty = await target.list().isEmpty;
      if (!targetEmpty) return LegacyAdoption.ready; // 不合并、不覆盖。
      await target.delete();
    }
    await Directory(fix(layout.rootDir)).create(recursive: true);
    await _assertNoLinkComponents(
      _octopusChain(
        appDataDir,
        <String>['accounts', profile.value],
        separator,
      ),
    );
    await legacy.rename(target.path);
    await _assertNoLinkComponents(
      _octopusChain(
        appDataDir,
        <String>['accounts', profile.value, 'hub'],
        separator,
      ),
    );
    return LegacyAdoption.ready;
  } catch (_swE, _swSt) { logSwallowed('account_profile.dart', _swE, _swSt);
    return LegacyAdoption.deferred;
  }
}
