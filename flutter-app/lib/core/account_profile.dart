import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';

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
  Future<void> ensureDirectories({String separator = '\\'}) async {
    for (final String dir in allDirs) {
      final String path =
          separator == '\\' ? dir : dir.replaceAll('\\', separator);
      await Directory(path).create(recursive: true);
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

/// 首次启用多账号时, 把旧版单账号 Hub 数据整目录认领给当前
/// 账号: %APPDATA%\Octopus\hub -> accounts\<id>\hub。只在目标
/// 目录还不存在 (或为空) 且旧目录存在时移动; 两边都有数据时
/// 不合并、不覆盖, 旧目录原样留着。返回 true = 调用方可以
/// 安全地按新目录启动 (已移动 / 无需移动); false = 移动失败
/// (如旧 Hub 还占着文件), 调用方应继续用旧目录, 下次再试,
/// 不能在空的新目录上启动把用户数据"弄丢"。
///
/// 调用前必须先停掉内嵌 Hub。separator 只给测试用 (见
/// AccountDataLayout.ensureDirectories)。
Future<bool> adoptLegacyHubDataDir({
  required String appDataDir,
  required AccountProfileId profile,
  String separator = '\\',
}) async {
  String fix(String path) =>
      separator == '\\' ? path : path.replaceAll('\\', separator);
  final Directory legacy = Directory(fix(legacyHubDataDir(appDataDir)));
  final AccountDataLayout layout =
      AccountDataLayout(appDataDir: appDataDir, profile: profile);
  final Directory target = Directory(fix(layout.hubDataDir));
  try {
    if (!await legacy.exists()) return true;
    if (await target.exists()) {
      final bool targetEmpty = await target.list().isEmpty;
      if (!targetEmpty) return true; // 两边都有数据: 不动旧目录。
      await target.delete();
    }
    await Directory(fix(layout.rootDir)).create(recursive: true);
    await legacy.rename(target.path);
    return true;
  } catch (_) {
    return false;
  }
}
