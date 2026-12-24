import 'dart:convert';

import 'package:crypto/crypto.dart';

import 'api_client.dart';
import 'connector_sync_pipeline.dart'
    show ClearedKind, TombstonePair, effTombStamp;
import 'errors.dart';
import 'models.dart';
import 'app_log.dart';

/// 身份清洗规范化层 (本机与云端快照同口径, 单一入口):
/// third_party_connectors 的 cleanThirdParty* 委托到这里,
/// 快照 identities/stable_id 进裁决前先过同一清洗, 坏形状
/// 丢弃、email 小写, 不让云端坏身份与本机去重键分叉。
const String connectorFormatControlBmpPattern =
    r'\u00AD\u0600-\u0605\u061C\u06DD\u070F\u0890\u0891\u08E2'
    r'\u180E\u200B-\u200F\u202A-\u202E\u2060-\u206F'
    r'\uFEFF\uFFF9-\uFFFB';
const String connectorFormatControlAstralPattern =
    r'\uD804\uDCBD|\uD804\uDCCD|\uD80D[\uDC30-\uDC3F]|'
    r'\uD82F[\uDCA0-\uDCA3]|\uD834[\uDD73-\uDD7A]|'
    r'\uDB40\uDC01|\uDB40[\uDC20-\uDC7F]';

final RegExp connectorStableBadChars = RegExp(
  r'[\s\u0000-\u001F\u007F-\u009F' +
      connectorFormatControlBmpPattern +
      r']|' +
      connectorFormatControlAstralPattern,
);

String? cleanConnectorStableId(String? raw) {
  if (raw == null) return null;
  if (raw.isEmpty || raw.length > 256) return null;
  if (raw.contains(connectorStableBadChars)) return null;
  return raw;
}

List<String> cleanConnectorIdentities(Object? raw) {
  if (raw is! List) return const <String>[];
  final List<String> out = <String>[];
  for (final Object? item in raw) {
    if (item is! String) continue;
    final String? clean = cleanConnectorStableId(item);
    if (clean == null) continue;
    final int colon = clean.indexOf(':');
    if (colon <= 0 || colon == clean.length - 1) continue;
    final String namespace = clean.substring(0, colon);
    if (!RegExp(r'^[a-z][a-z0-9-]*$').hasMatch(namespace)) continue;
    String value = clean.substring(colon + 1);
    if (namespace == 'email') {
      value = value.toLowerCase();
      if (!RegExp(r'^[^@\s]+@[^@\s]+\.[^@\s]+$').hasMatch(value)) {
        continue;
      }
    }
    final String identity = '$namespace:$value';
    if (!out.contains(identity)) out.add(identity);
  }
  return out;
}

/// 连接器凭据云端同步 (用户 2026-12-19 定: 连接器/密钥/文件全走云,
/// 公测所有用户数据全上云)。
///
/// 墓碑对双记录 (设计 v1.4 M1-1b + 双记录架构, 服务端写层强制
/// 单调/fold/backfill/详情 join, 见服务端说明 C1/C4):
/// - 凭据 connector.<转义连接器id>.<转义账号id>, 值 JSON
///   {key,label,stable_id,identities,connected_at,base_url,
///   version,fingerprint}, fingerprint = 密钥 sha256, key
///   永不回管理端。
/// - 现墓碑 connector-tombstone.<...>: 存在 iff 现墓碑在场,
///   值含 tomb_stamp 且行 updated_at == tomb_stamp (服务端赋戳,
///   客户端入参戳不采信)。
/// - 水位 connector-cleared.<...>: 存在 = 墓碑对 known, 值
///   {cleared_stamp, cleared_kind} 为 clearedStamp 水位;
///   {null,null} = known-null marker (已判定从未断开)。
/// - 两记录皆 absent = eff 未知 (遗留消失/非法删), 严禁读作
///   eff=null 已知 (架构补充, C2 未知守卫 fail-closed)。
/// - effTombStamp = max(tombStamp, clearedStamp) 单点定义在
///   管线模块, 本文件只采集分量, 不自带裁决。
/// - 版本权威是服务端戳 (vault updated_at / tomb_stamp /
///   cleared_stamp), 不是客户端墙钟 (B-RESURRECT-R2):
///   客户端 version 字段只作 max-seen 单调推进的入参
///   (nextVersion = max(请求版本, 已见最大版本+1))。
/// - 写动作是管线原语 (v1.1 N4): PushCredential 只 PUT 凭据,
///   ClearTombstone 只由管线保留格输出 (fold), 本文件不链式
///   自清墓碑、不自带门裁决。
/// - 云端读失败与真空分开: 快照失败 ok=false, 调用方不补推,
///   退避熔断, 宕机不放大请求。
/// 全部 best-effort: 云端不可达不挡本机连接, 不记密钥值。
class ConnectorCloudSync {
  ConnectorCloudSync(this._api, {DateTime Function()? now})
    : _now = now ?? DateTime.now;

  final ApiClient _api;
  final DateTime Function() _now;

  int _failures = 0;
  DateTime? _nextRetryAt;

  /// 已见最大版本 (服务端戳/客户端版本): 新写版本单调推进,
  /// 不因本机慢钟写出比已见墓碑更旧的版本。
  int _maxSeenVersion = 0;

  int nextVersion(int? requested) {
    final int candidate = requested ?? _nowMs();
    final int version =
        candidate > _maxSeenVersion ? candidate : _maxSeenVersion + 1;
    _maxSeenVersion = version;
    return version;
  }

  static const String _prefix = 'connector';
  static const String _tombstonePrefix = 'connector-tombstone';
  static const String _clearedPrefix = 'connector-cleared';

  /// 段转义: '_' -> '__', '.' -> '_d', 其余非 [A-Za-z0-9-] 字符
  /// -> '_u<hex>_'。结果只含密钥名合法字符且不含点号分隔符。
  static String escapeSegment(String raw) {
    final StringBuffer out = StringBuffer();
    for (final int unit in raw.codeUnits) {
      final String ch = String.fromCharCode(unit);
      if (ch == '_') {
        out.write('__');
      } else if (ch == '.') {
        out.write('_d');
      } else if (RegExp(r'^[A-Za-z0-9-]$').hasMatch(ch)) {
        out.write(ch);
      } else {
        out.write('_u${unit.toRadixString(16)}_');
      }
    }
    return out.toString();
  }

  static String? unescapeSegment(String escaped) {
    final StringBuffer out = StringBuffer();
    int i = 0;
    while (i < escaped.length) {
      final String ch = escaped[i];
      if (ch != '_') {
        out.write(ch);
        i++;
        continue;
      }
      if (i + 1 >= escaped.length) return null;
      final String next = escaped[i + 1];
      if (next == '_') {
        out.write('_');
        i += 2;
      } else if (next == 'd') {
        out.write('.');
        i += 2;
      } else if (next == 'u') {
        final int end = escaped.indexOf('_', i + 2);
        if (end < 0) return null;
        final int? unit = int.tryParse(
          escaped.substring(i + 2, end),
          radix: 16,
        );
        if (unit == null) return null;
        out.writeCharCode(unit);
        i = end + 1;
      } else {
        return null;
      }
    }
    final String value = out.toString();
    return value.isEmpty ? null : value;
  }

  static String secretName(String connectorId, String accountId) =>
      '$_prefix.${escapeSegment(connectorId)}.${escapeSegment(accountId)}';

  static String tombstoneName(String connectorId, String accountId) =>
      '$_tombstonePrefix.${escapeSegment(connectorId)}'
      '.${escapeSegment(accountId)}';

  /// 水位记录名 (v1.4 双记录): 服务端管理, 客户端只读不直写、
  /// 不删 (DELETE cleared 服务端拒绝, C1)。
  static String clearedName(String connectorId, String accountId) =>
      '$_clearedPrefix.${escapeSegment(connectorId)}'
      '.${escapeSegment(accountId)}';

  /// 解析三类条目名。cleared 字段为 v1.4 新增, 既有调用方只读
  /// connectorId/accountId/tombstone, 加字段兼容; tombstone 与
  /// cleared 互斥, 两者皆 false 即凭据条目。
  static ({
    String connectorId,
    String accountId,
    bool tombstone,
    bool cleared,
  })?
  parseSecretName(String name) {
    final List<String> parts = name.split('.');
    if (parts.length != 3) return null;
    final bool tombstone = parts.first == _tombstonePrefix;
    final bool cleared = parts.first == _clearedPrefix;
    if (!tombstone && !cleared && parts.first != _prefix) return null;
    final String? connectorId = unescapeSegment(parts[1]);
    final String? accountId = unescapeSegment(parts[2]);
    if (connectorId == null || accountId == null) return null;
    return (
      connectorId: connectorId,
      accountId: accountId,
      tombstone: tombstone,
      cleared: cleared,
    );
  }

  static String fingerprintOf(String key) =>
      sha256.convert(utf8.encode(key)).toString();

  int _nowMs() => _now().millisecondsSinceEpoch;

  void _seeStamp(int? stamp) {
    if (stamp != null && stamp > _maxSeenVersion) {
      _maxSeenVersion = stamp;
    }
  }

  /// cleared_kind 线上字符串 -> 管线枚举; 非法值回 null,
  /// 调用方按形状坏 fail-closed (pairKnown=false / readOk=false),
  /// 不猜种类 (v1.4: fence 与 real 处置不同)。
  static ClearedKind? clearedKindOf(String? raw) {
    if (raw == 'real') return ClearedKind.real;
    if (raw == 'migrationFence') return ClearedKind.migrationFence;
    return null;
  }

  static String? _clearedKindName(Object? raw) {
    if (raw == 'real' || raw == 'migrationFence') return raw as String;
    return null;
  }

  /// 水位形状校验 (服务端形状: {null,null} known-null 或
  /// {int, real|migrationFence}): 戳/kind 一有一无或 kind 非法
  /// 即形状坏, 返回 false, 调用方 fail-closed。
  static bool _clearedShapeOk(Object? stamp, Object? kind) {
    if (stamp == null && kind == null) return true;
    return stamp is int && _clearedKindName(kind) != null;
  }

  /// PushCredential 原语 (v1.1 N4): 只 PUT 凭据, 不链式删墓碑。
  /// 旧版删墓碑门 (B-TOMB-GATE-R3) 已删: ClearTombstone 只由
  /// 管线保留格在下一轮输出 (credStamp >= eff 时 fold, N4-iv/
  /// N5), Push 成功本轮不顺手清, 避免快钟/并发 remove 的墓碑
  /// 被链式动作抹掉、水位证据丢失。服务端 PUT 凭据时同事务
  /// ensure cleared marker (C1), 客户端不直写水位。
  /// 返回写成功与否, 失败 fallback 由管线声明 (N4)。
  Future<bool> pushAccount({
    required String connectorId,
    required String accountId,
    required String key,
    String? label,
    String? stableId,
    List<String> identities = const <String>[],
    DateTime? connectedAt,
    String? baseUrl,
    int? version,
  }) async {
    final int assigned = nextVersion(version);
    try {
      await _api.putSecret(
        name: secretName(connectorId, accountId),
        value: jsonEncode(<String, Object?>{
          'key': key,
          if (label != null) 'label': label,
          if (stableId != null) 'stable_id': stableId,
          if (identities.isNotEmpty) 'identities': identities.join('\n'),
          if (connectedAt != null)
            'connected_at': connectedAt.toIso8601String(),
          if (baseUrl != null) 'base_url': baseUrl,
          'version': assigned,
          'fingerprint': fingerprintOf(key),
        }),
      );
      return true;
    } catch (_swE, _swSt) { logSwallowed('connector_cloud_sync.dart', _swE, _swSt);
      // 云端不可达: 本机缓存仍在, 下次列表补推。
      return false;
    }
  }

  /// WriteTombstoneOnly 原语 (v1.1 N4, A3(v) 云空只写墓碑传播、
  /// S3-1 Clear 后凭据消失补墓碑): PUT 墓碑 deleted:true 带身份,
  /// 服务端赋 tomb_stamp=max(now, eff+1) 并 ensure marker (C1),
  /// 客户端 version 只作单调入参、不采信为戳。返回成败。
  Future<bool> writeTombstoneOnly(
    String connectorId,
    String accountId, {
    String? label,
    String? stableId,
    List<String> identities = const <String>[],
    int? version,
  }) async {
    final int assigned = nextVersion(version);
    try {
      await _api.putSecret(
        name: tombstoneName(connectorId, accountId),
        value: jsonEncode(<String, Object?>{
          'deleted': true,
          if (label != null) 'label': label,
          if (stableId != null) 'stable_id': stableId,
          if (identities.isNotEmpty) 'identities': identities.join('\n'),
          'version': assigned,
        }),
      );
      return true;
    } catch (_swE, _swSt) { logSwallowed('connector_cloud_sync.dart', _swE, _swSt);
      return false;
    }
  }

  /// WriteTombstoneAndDeleteCredential 原语 (v1.1 N4, A1/A3(ii)):
  /// 先写墓碑再删凭据, 陈旧设备靠 eff 版本裁决不得补推复活。
  /// 墓碑 PUT 失败不删凭据并返回 false (B-RESURRECT-R2 c),
  /// 调用方按管线 fallback 落待删意图重试; 删凭据 404 = 凭据
  /// 本就不存在, 删除传播成立; 其余失败 false (B-DELETE-RETRY-R5,
  /// 重试重 PUT 墓碑拿严格更新的服务端戳收敛, 等戳平局凭据胜,
  /// 吞失败会让删除意图永久丢失, 故不得恒返回 true)。
  Future<bool> removeAccount(
    String connectorId,
    String accountId, {
    String? label,
    String? stableId,
    List<String> identities = const <String>[],
    int? version,
  }) async {
    final bool written = await writeTombstoneOnly(
      connectorId,
      accountId,
      label: label,
      stableId: stableId,
      identities: identities,
      version: version,
    );
    if (!written) return false;
    return deleteCredentialOnly(connectorId, accountId);
  }

  /// DeleteCredentialOnly 原语 (v1.1 N4): 只删凭据不写墓碑,
  /// 同身份重复条目清理 (去重孤儿) 与墓碑后残留清理用, 带身份
  /// 墓碑会误杀同身份幸存者, 故与 removeAccount 分开。
  /// 返回成败 (旧调用方忽略返回值兼容): 404 = 凭据本就不存在,
  /// 目标态已达成记成功; 其余失败 false, 由管线 fallback
  /// 保留清理清单下一轮重试 (N4 孤儿行)。
  Future<bool> deleteCredentialOnly(
    String connectorId,
    String accountId,
  ) async {
    try {
      await _api.deleteSecret(secretName(connectorId, accountId));
      return true;
    } on ApiException catch (e) {
      return e.statusCode == 404;
    } catch (_swE, _swSt) { logSwallowed('connector_cloud_sync.dart', _swE, _swSt);
      return false;
    }
  }

  /// ClearTombstone 原语 (v1.1 N4 保留格 + v1.4 fold):
  /// DELETE 墓碑名, 服务端同事务 fold: cleared 升
  /// max(旧水位, 被清 tomb_stamp) 且 kind=real, 再删墓碑行,
  /// eff 证据不丢 (C1)。404 = 墓碑已不在 (已被 fold/并发清除),
  /// 目标态已达成记成功; 其余失败 false, 无意图登记, 下一轮
  /// 保留格重输出 (N4)。执行前墓碑对整对重读比对 (vii) 在
  /// 执行器层走 detailTriple, 本原语不自带裁决。
  Future<bool> clearTombstone(String connectorId, String accountId) async {
    try {
      await _api.deleteSecret(tombstoneName(connectorId, accountId));
      return true;
    } on ApiException catch (e) {
      return e.statusCode == 404;
    } catch (_swE, _swSt) { logSwallowed('connector_cloud_sync.dart', _swE, _swSt);
      return false;
    }
  }

  /// 执行前云详情重读三元组 (v1.2 M1-1 + v1.4 (vii) 墓碑对
  /// 逐分量): 凭据存在性 + 指纹 + 墓碑对, 一次读优先。
  ///
  /// - 凭据详情 join (C1): fields 含 pair_known 即服务端已
  ///   join tomb_stamp/cleared_stamp/cleared_kind/pair_known
  ///   (显式 null), 三行单语句快照无撕裂, 一次读定案。
  /// - 凭据不存在 (404) 或 join 字段缺失 (旧服务端): 三明治读
  ///   cleared -> tombstone -> cleared 详情, 两次 cleared 分量
  ///   不等 = 撕裂对读, readOk=false 按 (vi) 否决。
  /// - 凭据读非 404 失败: 存在性未知, readOk=false, 不拿
  ///   三明治分量冒充存在性结论。
  /// - 全部/任一分量读失败、形状坏: readOk=false fail-closed,
  ///   调用方不得只比读到的分量 (M1-1)。
  /// credStamp: SecretDetail 无服务端 updated_at 字段, 服务端
  /// join 已回 fields cred_stamp, 只认该字段, 缺失 (旧服务端)
  /// 记 null = 未知; 客户端
  /// version 字段是墙钟派生值, 永不冒充服务端 credStamp。
  Future<CloudDetailTriple> detailTriple(
    String connectorId,
    String accountId,
  ) async {
    SecretDetail? cred;
    bool credMissing = false;
    try {
      cred = await _api.getSecretDetail(secretName(connectorId, accountId));
    } on ApiException catch (e) {
      if (e.statusCode != 404) return const CloudDetailTriple.failed();
      credMissing = true;
    } catch (_swE, _swSt) { logSwallowed('connector_cloud_sync.dart', _swE, _swSt);
      return const CloudDetailTriple.failed();
    }

    // join 四字段齐全 (显式 null) 才一次读定案; 只见 pair_known
    // 缺其余分量按旧服务端处理, 落三明治读, 不拿缺分量定案。
    if (cred != null &&
        cred.fields.containsKey('pair_known') &&
        cred.fields.containsKey('tomb_stamp') &&
        cred.fields.containsKey('cleared_stamp') &&
        cred.fields.containsKey('cleared_kind')) {
      final Map<String, Object?> fields = cred.fields;
      final Object? pairKnownRaw = fields['pair_known'];
      final Object? tombRaw = fields['tomb_stamp'];
      final Object? clearedRaw = fields['cleared_stamp'];
      final Object? kindRaw = fields['cleared_kind'];
      // join 形状校验: pair_known 必 bool, 戳必 int|null,
      // 水位戳/kind 必成对合法; pair_known=false 时两戳必 null
      // (服务端形状), 矛盾即形状坏 fail-closed。
      if (pairKnownRaw is! bool ||
          (tombRaw != null && tombRaw is! int) ||
          !_clearedShapeOk(clearedRaw, kindRaw) ||
          (!pairKnownRaw && (tombRaw != null || clearedRaw != null))) {
        return const CloudDetailTriple.failed();
      }
      _seeStamp(tombRaw as int?);
      _seeStamp(clearedRaw as int?);
      return CloudDetailTriple(
        readOk: true,
        exists: true,
        fingerprint: _text(fields, 'fingerprint'),
        pair: TombstonePair(
          tombStamp: tombRaw,
          clearedStamp: clearedRaw,
          clearedKind: clearedKindOf(_clearedKindName(kindRaw)),
          pairKnown: pairKnownRaw,
        ),
        credStamp: fields['cred_stamp'] is int
            ? fields['cred_stamp'] as int
            : null,
      );
    }

    // 三明治读: cleared 两读夹 tombstone 一读 (M1-1)。
    final _ClearedRead first = await _readCleared(connectorId, accountId);
    if (!first.readOk) return const CloudDetailTriple.failed();
    final _TombstoneRead tomb = await _readTombstone(
      connectorId,
      accountId,
    );
    if (!tomb.readOk) return const CloudDetailTriple.failed();
    final _ClearedRead second = await _readCleared(connectorId, accountId);
    if (!second.readOk || second != first) {
      return const CloudDetailTriple.failed();
    }
    _seeStamp(tomb.tombStamp);
    _seeStamp(first.clearedStamp);
    return CloudDetailTriple(
      readOk: true,
      exists: !credMissing,
      fingerprint: cred == null ? null : _text(cred.fields, 'fingerprint'),
      pair: TombstonePair(
        tombStamp: tomb.tombStamp,
        clearedStamp: first.clearedStamp,
        clearedKind: clearedKindOf(first.clearedKind),
        // 任一记录在场 = pair known; 两皆 absent = eff 未知
        // (架构补充), 不读作 known-null。
        pairKnown: first.present || tomb.present,
      ),
      credStamp: cred != null && cred.fields['cred_stamp'] is int
          ? cred.fields['cred_stamp'] as int
          : null,
    );
  }

  /// 三明治分量读: cleared 详情。404 = 记录 absent (分量已知),
  /// 其余失败/形状坏 readOk=false。
  Future<_ClearedRead> _readCleared(
    String connectorId,
    String accountId,
  ) async {
    try {
      final SecretDetail detail = await _api.getSecretDetail(
        clearedName(connectorId, accountId),
      );
      final Object? stamp = detail.fields['cleared_stamp'];
      final Object? kind = detail.fields['cleared_kind'];
      // 显式 null 是分量: 两键缺任一即形状坏, 不读作 known-null。
      if (!detail.fields.containsKey('cleared_stamp') ||
          !detail.fields.containsKey('cleared_kind') ||
          !_clearedShapeOk(stamp, kind)) {
        return const _ClearedRead.failed();
      }
      return _ClearedRead(
        readOk: true,
        present: true,
        clearedStamp: stamp as int?,
        clearedKind: _clearedKindName(kind),
      );
    } on ApiException catch (e) {
      if (e.statusCode == 404) {
        return const _ClearedRead(readOk: true, present: false);
      }
      return const _ClearedRead.failed();
    } catch (_swE, _swSt) { logSwallowed('connector_cloud_sync.dart', _swE, _swSt);
      return const _ClearedRead.failed();
    }
  }

  /// 三明治分量读: tombstone 详情。404 = 现墓碑 absent;
  /// 在场但详情无 tomb_stamp (旧服务端形状) 无服务端戳可定,
  /// 客户端 version 不冒充, readOk=false fail-closed。
  Future<_TombstoneRead> _readTombstone(
    String connectorId,
    String accountId,
  ) async {
    try {
      final SecretDetail detail = await _api.getSecretDetail(
        tombstoneName(connectorId, accountId),
      );
      final Object? stamp = detail.fields['tomb_stamp'];
      if (stamp is! int) return const _TombstoneRead.failed();
      return _TombstoneRead(readOk: true, present: true, tombStamp: stamp);
    } on ApiException catch (e) {
      if (e.statusCode == 404) {
        return const _TombstoneRead(readOk: true, present: false);
      }
      return const _TombstoneRead.failed();
    } catch (_swE, _swSt) { logSwallowed('connector_cloud_sync.dart', _swE, _swSt);
      return const _TombstoneRead.failed();
    }
  }

  static String? _text(Map<String, Object?> fields, String key) {
    final Object? value = fields[key];
    return value is String && value.trim().isNotEmpty ? value.trim() : null;
  }

  /// 云端快照: 凭据条目 + 墓碑对 (双记录按身份合并), 按
  /// connectorId 分组。读失败 ok=false (与真空分开), 退避期内
  /// 不发请求。
  ///
  /// 墓碑对合并 (v1.4): tombstone 条目给 tombStamp (详情
  /// tomb_stamp 优先, 回退行 updated_at ms, 两者同值是服务端
  /// 不变量), cleared 条目给 clearedStamp/clearedKind; 只有
  /// cleared 记录的身份也进 tombstones 列表 (tombStamp=null
  /// 水位对, 含 known-null marker); 身份字段 tombstone 优先、
  /// cleared 兜底; pairKnown = 任一记录在场且分量读全。
  /// 详情读失败分量 fail-closed: tombStamp 回退 updated_at
  /// (现戳证据保留, 真实压制仍可判), 但 cleared 读不到/
  /// 任一 pair 记录详情失败/水位形状坏一律 pairKnown=false
  /// (eff 未知, 走 C2 守卫), 不把读不到读成水位为 null。
  /// 无任一 pair 记录的凭据身份不合成 tombstones 条目:
  /// 调用方查不到对 = 两记录皆 absent = eff 未知
  /// (TombstonePair.absent), known-empty 只认 marker 在场或
  /// detailTriple pair_known=true, 不得默认 known。
  /// force=true 为用户保存手势探活: 绕过退避窗直读, 失败不
  /// 新设退避 (手势本身限频), 避免离线保存把恢复后的首轮
  /// list 挡在退避窗内、explicitSave 意图迟迟不结算。
  /// list 等非手势读仍走退避防宕机请求风暴 (B-PERF)。
  Future<CloudConnectorSnapshot> snapshot({bool force = false}) async {
    final DateTime now = _now();
    final DateTime? retryAt = _nextRetryAt;
    if (!force && retryAt != null && now.isBefore(retryAt)) {
      return const CloudConnectorSnapshot(ok: false);
    }
    final List<SecretEntry> entries;
    try {
      entries = await _api.listSecrets();
    } catch (_swE, _swSt) { logSwallowed('connector_cloud_sync.dart', _swE, _swSt);
      if (!force) {
        _failures++;
        final int backoffSeconds =
            _failures >= 4 ? 300 : 30 << (_failures - 1);
        _nextRetryAt = now.add(Duration(seconds: backoffSeconds));
      }
      return const CloudConnectorSnapshot(ok: false);
    }
    _failures = 0;
    _nextRetryAt = null;
    final Map<String, List<CloudConnectorAccount>> accounts =
        <String, List<CloudConnectorAccount>>{};
    // 墓碑对累积器按身份键保序 (首见顺序与旧版条目序一致)。
    final Map<String, _PairAccum> pairs = <String, _PairAccum>{};
    for (final SecretEntry entry in entries) {
      final parsed = parseSecretName(entry.name);
      if (parsed == null) continue;
      Map<String, Object?> fields = const <String, Object?>{};
      bool detailOk = false;
      bool passwordSet = false;
      try {
        final SecretDetail detail = await _api.getSecretDetail(entry.name);
        fields = detail.fields;
        passwordSet = detail.passwordSetKnown && detail.passwordSet;
        detailOk = detail.structured;
      } catch (_swE, _swSt) { logSwallowed('connector_cloud_sync.dart', _swE, _swSt);
        detailOk = false;
      }
      String? text(String k) => _text(fields, k);

      final int? entryStamp = entry.updatedAt?.millisecondsSinceEpoch;
      _seeStamp(entryStamp);
      final List<String> identities = cleanConnectorIdentities(
        (text('identities') ?? '')
            .split('\n')
            .where((String e) => e.isNotEmpty)
            .toList(),
      );
      if (parsed.tombstone || parsed.cleared) {
        final _PairAccum accum = pairs.putIfAbsent(
          '${parsed.connectorId}\u0000${parsed.accountId}',
          () => _PairAccum(parsed.connectorId, parsed.accountId),
        );
        if (parsed.tombstone) {
          accum.tombPresent = true;
          // tomb_stamp 优先, 回退 updated_at ms; 详情失败时
          // fields 为空, 自然回退 updated_at (现戳证据保留)。
          final Object? tombRaw = fields['tomb_stamp'];
          accum.tombStamp = tombRaw is int ? tombRaw : entryStamp;
          _seeStamp(accum.tombStamp);
          // 详情失败或现墓碑在场却无戳可定: 分量未知 fail-closed。
          if (!detailOk || accum.tombStamp == null) {
            accum.detailFailed = true;
          }
          accum.tombLabel = text('label');
          accum.tombStableId = cleanConnectorStableId(text('stable_id'));
          accum.tombIdentities = identities;
        } else {
          accum.clearedPresent = true;
          final Object? stampRaw = fields['cleared_stamp'];
          final Object? kindRaw = fields['cleared_kind'];
          if (detailOk &&
              fields.containsKey('cleared_stamp') &&
              fields.containsKey('cleared_kind') &&
              _clearedShapeOk(stampRaw, kindRaw)) {
            accum.clearedStamp = stampRaw as int?;
            accum.clearedKind = _clearedKindName(kindRaw);
          } else {
            // 详情失败或水位形状坏: cleared 分量未知,
            // pairKnown=false fail-closed, 不记 null 水位。
            accum.detailFailed = true;
          }
          _seeStamp(accum.clearedStamp);
          accum.clearedLabel = text('label');
          accum.clearedStableId = cleanConnectorStableId(text('stable_id'));
          accum.clearedIdentities = identities;
        }
      } else {
        // 版本权威: 服务端 updated_at 优先, 客户端 version 只回退。
        final int version =
            entryStamp ??
            (fields['version'] is int ? fields['version'] as int : null) ??
            0;
        _seeStamp(version);
        final String? fingerprint = text('fingerprint');
        // 降级判定 (B-DEGRADED): 过期 / 零授权 / 值形状坏
        // (详情不可读、无密码字段、无指纹) 都不标已连可用。
        final bool usable =
            detailOk &&
            passwordSet &&
            fingerprint != null &&
            !entry.expired &&
            entry.agentIds.isNotEmpty;
        accounts
            .putIfAbsent(parsed.connectorId, () => <CloudConnectorAccount>[])
            .add(
              CloudConnectorAccount(
                connectorId: parsed.connectorId,
                accountId: parsed.accountId,
                label: text('label'),
                stableId: cleanConnectorStableId(text('stable_id')),
                identities: identities,
                connectedAt: DateTime.tryParse(text('connected_at') ?? ''),
                baseUrl: text('base_url'),
                version: version,
                fingerprint: fingerprint,
                expired: entry.expired,
                agentIds: entry.agentIds,
                usable: usable,
              ),
            );
      }
    }
    final Map<String, List<CloudConnectorTombstone>> tombstones =
        <String, List<CloudConnectorTombstone>>{};
    for (final _PairAccum accum in pairs.values) {
      tombstones
          .putIfAbsent(accum.connectorId, () => <CloudConnectorTombstone>[])
          .add(
            CloudConnectorTombstone(
              connectorId: accum.connectorId,
              accountId: accum.accountId,
              // 身份字段 tombstone 优先, cleared 兜底。
              label: accum.tombLabel ?? accum.clearedLabel,
              stableId: accum.tombStableId ?? accum.clearedStableId,
              identities: accum.tombIdentities.isNotEmpty
                  ? accum.tombIdentities
                  : accum.clearedIdentities,
              tombStamp: accum.tombPresent ? accum.tombStamp : null,
              clearedStamp: accum.clearedStamp,
              clearedKind: accum.clearedKind,
              // 任一记录在场且分量读全才 known; 详情失败
              // 分量记未知 fail-closed (C2)。
              pairKnown:
                  (accum.tombPresent || accum.clearedPresent) &&
                  !accum.detailFailed,
            ),
          );
    }
    return CloudConnectorSnapshot(
      ok: true,
      accounts: accounts,
      tombstones: tombstones,
    );
  }
}

/// 快照墓碑对合并累积器 (双记录分量分开记, 合并时定 pairKnown)。
class _PairAccum {
  _PairAccum(this.connectorId, this.accountId);

  final String connectorId;
  final String accountId;
  bool tombPresent = false;
  bool clearedPresent = false;

  /// 任一 pair 记录详情读失败或水位形状坏: eff 未知。
  bool detailFailed = false;
  int? tombStamp;
  int? clearedStamp;
  String? clearedKind;
  String? tombLabel;
  String? tombStableId;
  List<String> tombIdentities = const <String>[];
  String? clearedLabel;
  String? clearedStableId;
  List<String> clearedIdentities = const <String>[];
}

/// 三明治 cleared 分量读结果, 两读相等才不撕裂 (M1-1)。
class _ClearedRead {
  const _ClearedRead({
    required this.readOk,
    this.present = false,
    this.clearedStamp,
    this.clearedKind,
  });

  const _ClearedRead.failed() : readOk = false, present = false,
      clearedStamp = null, clearedKind = null;

  final bool readOk;
  final bool present;
  final int? clearedStamp;
  final String? clearedKind;

  @override
  bool operator ==(Object other) =>
      other is _ClearedRead &&
      other.present == present &&
      other.clearedStamp == clearedStamp &&
      other.clearedKind == clearedKind;

  @override
  int get hashCode => Object.hash(present, clearedStamp, clearedKind);
}

/// 三明治 tombstone 分量读结果。
class _TombstoneRead {
  const _TombstoneRead({
    required this.readOk,
    this.present = false,
    this.tombStamp,
  });

  const _TombstoneRead.failed()
    : readOk = false,
      present = false,
      tombStamp = null;

  final bool readOk;
  final bool present;
  final int? tombStamp;
}

/// 执行前云详情重读三元组 (v1.2 M1-1 + v1.4): 凭据存在性 +
/// 指纹 + 墓碑对。readOk=false 按 (vi) 否决, 不得只比读到
/// 的分量; pair 为管线 TombstonePair, (vii) 逐分量比对。
class CloudDetailTriple {
  const CloudDetailTriple({
    required this.readOk,
    this.exists = false,
    this.fingerprint,
    this.pair = const TombstonePair.absent(),
    this.credStamp,
  });

  const CloudDetailTriple.failed()
    : readOk = false,
      exists = false,
      fingerprint = null,
      pair = const TombstonePair.absent(),
      credStamp = null;

  final bool readOk;

  /// 云凭据是否存在; readOk=false 时无意义, 不得据此裁决。
  final bool exists;
  final String? fingerprint;
  final TombstonePair pair;

  /// 凭据服务端戳; 现行详情/join 未回此分量时为 null (未知),
  /// 见 detailTriple 注释, 不得用客户端 version 冒充。
  final int? credStamp;
}

/// 云端一条连接器凭据的可见元数据 (不含密钥原文)。
class CloudConnectorAccount {
  const CloudConnectorAccount({
    required this.connectorId,
    required this.accountId,
    this.label,
    this.stableId,
    this.identities = const <String>[],
    this.connectedAt,
    this.baseUrl,
    this.version = 0,
    this.fingerprint,
    this.expired = false,
    this.agentIds = const <String>[],
    this.usable = false,
  });

  final String connectorId;
  final String accountId;
  final String? label;
  final String? stableId;
  final List<String> identities;
  final DateTime? connectedAt;
  final String? baseUrl;
  final int version;
  final String? fingerprint;
  final bool expired;
  final List<String> agentIds;

  /// 真实可用: 未过期、有授权、值形状完好。false = 降级展示。
  final bool usable;
}

/// 墓碑对 (v1.4 双记录合并视图): 现墓碑戳 + cleared 水位 +
/// pairKnown。eff = max(tombStamp, clearedStamp) 经管线单点
/// effTombStamp; pairKnown=false 或 migrationFence 时 eff
/// 未决, 调用方先走 C2 未知守卫, 不得把 eff 当已证实水位。
class CloudConnectorTombstone {
  const CloudConnectorTombstone({
    required this.connectorId,
    required this.accountId,
    this.label,
    this.stableId,
    this.identities = const <String>[],
    this.tombStamp,
    this.clearedStamp,
    this.clearedKind,
    this.pairKnown = true,
    int? version,
  }) : _legacyVersion = version;

  final String connectorId;
  final String accountId;
  final String? label;
  final String? stableId;
  final List<String> identities;

  /// 现墓碑服务端戳; null = 现墓碑不在场 (或戳读不到)。
  final int? tombStamp;

  /// cleared 水位戳; null = known-null marker 或分量未知
  /// (以 pairKnown 区分, 不得单看此字段判已知)。
  final int? clearedStamp;

  /// 水位种类线上字符串 'real' | 'migrationFence' | null。
  final String? clearedKind;

  /// 双记录是否在场可读; false = eff 未知 fail-closed。
  /// 缺省 true 对齐管线 TombstonePair, 快照采集显式赋值,
  /// 详情失败分量显式 false。
  final bool pairKnown;

  /// 旧构造入参兼容: 仅当双戳皆空时作 eff 回退, 新采集路径
  /// 不传, 不得用它冒充服务端戳写新代码。
  final int? _legacyVersion;

  /// effTombStamp (v1.4 单点): max(tombStamp, clearedStamp)。
  int? get eff =>
      effTombStamp(pair) ?? _legacyVersion;

  /// 兼容旧裁决读法: version = eff ?? 0, 旧版 t.version >
  /// credVersion 判死口径自动升级为 eff 口径 (水位压制同效,
  /// 等戳凭据胜不变)。pairKnown=false 时此值只是已读分量
  /// 下界, 新裁决必须先看 pairKnown/effKnown, 不得只读它。
  int get version => eff ?? 0;

  /// 管线墓碑对视图, 裁决/(vii) 比对统一入口。
  TombstonePair get pair => TombstonePair(
    tombStamp: tombStamp,
    clearedStamp: clearedStamp,
    clearedKind: ConnectorCloudSync.clearedKindOf(clearedKind),
    pairKnown: pairKnown,
  );
}

class CloudConnectorSnapshot {
  const CloudConnectorSnapshot({
    required this.ok,
    this.accounts = const <String, List<CloudConnectorAccount>>{},
    this.tombstones = const <String, List<CloudConnectorTombstone>>{},
  });

  /// false = 云端读失败/退避中, 与云端真空严格分开:
  /// 调用方此时只展示本机, 不补推、不删本机。
  final bool ok;
  final Map<String, List<CloudConnectorAccount>> accounts;
  final Map<String, List<CloudConnectorTombstone>> tombstones;
}
