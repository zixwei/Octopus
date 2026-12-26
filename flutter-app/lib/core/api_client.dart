import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:dio/dio.dart';
import 'package:dio/io.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_store.dart';
import 'badge_refresh.dart';
import 'billing_purchase.dart';
import 'config.dart';
import 'errors.dart';
import 'models.dart';
import 'l10n.dart';
import 'app_log.dart';

final Provider<ApiClient> apiClientProvider = Provider<ApiClient>(
  (ref) => ApiClient(authStore: ref.watch(authStoreProvider)),
);

/// Thin-client gate self-report (#x892lb P7): the cloud Hub refuses
/// sync writes from clients below these floors with 426. Keep
/// [kOctopusClientVersion] in sync with pubspec.yaml `version`
/// (0.1.90+90 at introduction); bump both together.
const String kOctopusClientVersion = '0.1.100';
const String kOctopusSyncProtocol = '2';

/// /bootstrap 首屏快照: 任一分区可为 null (服务端降级或形状
/// 不对), 调用方对 null 分区回退单端点。
class BootstrapSnapshot {
  const BootstrapSnapshot({this.agents, this.tasks, this.groupChats, this.needsYou});
  final List<Agent>? agents;
  final List<TaskItem>? tasks;
  final List<GroupChat>? groupChats;
  final Map<String, dynamic>? needsYou;
}

/// Agents 首屏三区结果 (bootstrap 探针 + approvals 并发, 分区回退后)。
class AgentsHomeData {
  const AgentsHomeData({
    required this.agents,
    required this.tasks,
    required this.approvals,
  });
  final List<Agent> agents;
  final List<TaskItem> tasks;
  final List<Approval> approvals;
}

/// 对 Dio 的统一封装: 自动附加租户密钥、超时控制、错误映射。
class ApiClient {
  ApiClient({
    required AuthStore authStore,
    Dio? dio,
    List<Duration> retryDelays = defaultRetryDelays,
  })  : _authStore = authStore,
        // B1: cascade must bind to the default Dio only, never to an
        // injected one (tests). B6 invariant: client idleTimeout
        // (60s) < server uvicorn timeout-keep-alive (75s), so the
        // client never reuses a connection the server already closed.
        _dio = dio ??
            (Dio()
              ..httpClientAdapter = IOHttpClientAdapter(
                createHttpClient: () => HttpClient()
                  ..idleTimeout = const Duration(seconds: 60)
                  ..maxConnectionsPerHost = 6,
              )),
        _retryDelays = retryDelays {
    _dio.options.connectTimeout = AppConfig.connectTimeout;
    _dio.options.receiveTimeout = AppConfig.receiveTimeout;
    _dio.interceptors.add(
      InterceptorsWrapper(onRequest: _onRequest),
    );
  }

  /// 远程模式经 Tailscale Funnel 跨境中继, 连接偶发被掐/超时
  /// (2026-12-15 真机 Agents 页红字"请求超时")。Hub 本身响应
  /// <1s, 失败几乎都是链路抖动, 自动重试即可自愈, 不该让用户
  /// 手动点重试。退避两档, 共 3 次尝试。
  static const List<Duration> defaultRetryDelays = <Duration>[
    Duration(milliseconds: 800),
    Duration(seconds: 2),
  ];

  final AuthStore _authStore;
  final Dio _dio;
  final List<Duration> _retryDelays;

  /// GET 短缓存 + 在途去重: 首屏多处同时拉同一接口只发一次,
  /// 5 秒内重复读直接用缓存; 任何写操作清缓存。
  static const Duration _getCacheTtl = Duration(seconds: 5);
  final Map<String, Future<dynamic>> _inFlightGets =
      <String, Future<dynamic>>{};
  final Map<String, ({dynamic data, DateTime expiresAt})> _getCache =
      <String, ({dynamic data, DateTime expiresAt})>{};

  /// #jty691 M5: ETag per cache key (endpoint+identity scope+
  /// normalized query, same key as _getCache); a per-key sequence
  /// stops a slow older response overwriting a newer ETag. The
  /// key already carries hubUrl + tenant-key hash, so a retained
  /// ETag can only revalidate inside its own auth scope.
  final Map<String, String> _etagByKey = <String, String>{};
  final Map<String, int> _etagSeqByKey = <String, int>{};

  /// Single invalidation pipeline: every write (and Hub switch,
  /// via hubUrl in the key) bumps generation and drops the
  /// in-flight map. A GET started before a write may still
  /// complete for its original caller, but never refills the
  /// cache and is never joined by post-write readers. Dropping
  /// the map does not cancel old futures; a duplicate concurrent
  /// request is the accepted cost.
  int _cacheGeneration = 0;

  void _invalidateGetCache() {
    _cacheGeneration++;
    _inFlightGets.clear();
    // Zero-304 fix (2026-12-25): invalidation must NOT drop the
    // ETag. Clearing body+ETag on every write/SSE event made the
    // next GET unconditional, so the Hub answered 200 with the
    // full body every poll (258 messages GETs, zero 304s). Keep
    // body+ETag as an UNVERIFIED pair: expiresAt is forced to
    // the epoch, so the retained body is never served directly;
    // the next GET revalidates with If-None-Match and only a
    // server 304 (auth checked server-side before 304) may
    // serve it and refresh the TTL, while a 200 replaces it.
    // Bodies without an ETag cannot revalidate, so they drop.
    // The per-key sequence stays monotonic across invalidation
    // so a pre-write in-flight response can never refill.
    final DateTime epoch = DateTime.fromMillisecondsSinceEpoch(0);
    for (final String k in _getCache.keys.toList()) {
      if (_etagByKey.containsKey(k)) {
        _getCache[k] = (data: _getCache[k]!.data, expiresAt: epoch);
      } else {
        _getCache.remove(k);
      }
    }
  }

  /// SSE 事件到达时调用: 事件意味着服务端状态已变, 缓存必须
  /// 失效, 否则事件触发的刷新会读到事件前数据。
  void invalidateGetCache() => _invalidateGetCache();

  /// B2-R3d: (hubUrl, tenantKey) 只捕获一次, 经 Options.extra 传给
  /// _onRequest, 组键与发请求用同一快照。组键后切档案, 请求仍按
  /// 捕获时的档案发, 响应按同档案的键落地, 不毒化异档案作用域。
  static const String _kSnapshotHubUrl = 'octopus.snapshot.hubUrl';
  static const String _kSnapshotTenantKey = 'octopus.snapshot.tenantKey';

  Options _snapshotOptions(String hubUrl, String? tenantKey) {
    return Options(extra: <String, dynamic>{
      _kSnapshotHubUrl: hubUrl,
      _kSnapshotTenantKey: tenantKey,
    });
  }

  /// Deep copy via JSON round-trip; null when not JSON-encodable
  /// (such payloads bypass the cache entirely).
  dynamic _deepCopy(dynamic data) {
    try {
      return jsonDecode(jsonEncode(data));
    } catch (_swE, _swSt) { logSwallowed('api_client.dart', _swE, _swSt);
      return null;
    }
  }

  Future<dynamic> _cachedGetData(
    String path,
    Map<String, dynamic>? queryParameters,
    Future<({dynamic data, String? etag, bool notModified})> Function(
            Options options, String? etag)
        load,
  ) async {
    // C1 capture discipline: scope + generation captured after the
    // credential reads, before load() issues the server read.
    final String hubUrl = await _authStore.readHubUrl();
    final String? tenantKey = await _authStore.readTenantKey();
    if (hubUrl.trim().isEmpty || tenantKey == null || tenantKey.isEmpty) {
      // Mid profile-switch: bypass cache read/write; F1 gate in
      // _onRequest rejects on this same empty snapshot, so a
      // profile that becomes ready a microtask later cannot make
      // this call read or fill another profile's cache.
      return (await load(_snapshotOptions(hubUrl, tenantKey), null)).data;
    }
    final String scope =
        sha256.convert(utf8.encode(tenantKey)).toString();
    final List<String> qkeys = (queryParameters?.keys.toList() ?? <String>[])
      ..sort();
    final String key;
    try {
      // C7: whole key JSON-encoded, no separator joins.
      key = jsonEncode(<String, dynamic>{
        'hub': hubUrl,
        'scope': scope,
        'path': path,
        'query': <String, dynamic>{
          for (final String k in qkeys) k: queryParameters![k],
        },
      });
    } catch (_swE, _swSt) { logSwallowed('api_client.dart', _swE, _swSt);
      // Unencodable query value bypasses cache, snapshot still applies.
      return (await load(_snapshotOptions(hubUrl, tenantKey), null)).data;
    }
    final int generation = _cacheGeneration;
    final ({dynamic data, DateTime expiresAt})? hit = _getCache[key];
    if (hit != null && DateTime.now().isBefore(hit.expiresAt)) {
      return _deepCopy(hit.data);
    }
    // Expired hit stays as the 304 body source until replaced (M5).
    final Future<dynamic>? pending = _inFlightGets[key];
    if (pending != null) {
      // Joiners get their own deep copy (C3).
      return pending.then((dynamic d) => _deepCopy(d) ?? d);
    }
    final int seq = (_etagSeqByKey[key] ?? 0) + 1;
    _etagSeqByKey[key] = seq;
    // Only send If-None-Match when the retained body it guards
    // is still here; an orphan ETag (body evicted) is dropped
    // with its body, never sent alone.
    final String? sentEtag = hit == null ? null : _etagByKey[key];
    if (hit == null) {
      _etagByKey.remove(key);
    }
    late final Future<dynamic> future;
    future = load(_snapshotOptions(hubUrl, tenantKey), sentEtag)
        .then((({dynamic data, String? etag, bool notModified}) result) {
      // 304: serve the retained copy only when we actually sent
      // its ETag, refresh TTL, clear error state by succeeding;
      // no redraw data change for callers (M5). Errors (401/403/
      // 5xx) never reach here: load throws, the retained body
      // is not replayed and its TTL is not refreshed.
      final dynamic data = result.notModified
          ? (sentEtag == null ? null : _deepCopy(hit?.data))
          : result.data;
      if (data == null) {
        throw StateError('304 without cached body for $path');
      }
      final dynamic copy = _deepCopy(data);
      if (copy != null &&
          generation == _cacheGeneration &&
          _etagSeqByKey[key] == seq) {
        while (_getCache.length >= 128 && !_getCache.containsKey(key)) {
          final String evicted = _getCache.keys.first;
          _getCache.remove(evicted);
          _etagByKey.remove(evicted);
        }
        _getCache[key] =
            (data: copy, expiresAt: DateTime.now().add(_getCacheTtl));
        if (result.etag != null) {
          _etagByKey[key] = result.etag!;
        } else if (!result.notModified) {
          // 200 without an ETag: the old ETag guards the old
          // body, not this one; drop it so a later 304 can
          // never serve a body the server did not confirm.
          _etagByKey.remove(key);
        }
      }
      return data;
    }).whenComplete(() {
      if (identical(_inFlightGets[key], future)) {
        _inFlightGets.remove(key);
      }
    });
    _inFlightGets[key] = future;
    return future;
  }

  Future<void> _onRequest(
    RequestOptions options,
    RequestInterceptorHandler handler,
  ) async {
    // B2-R3d: a caller that already captured credentials for cache
    // keying passes the same snapshot via extra; never re-read the
    // store here, or a profile switch between keying and sending
    // would land the new profile's data under the old profile's key.
    final Map<String, dynamic> extra = options.extra;
    final bool hasSnapshot = extra.containsKey(_kSnapshotHubUrl) &&
        extra.containsKey(_kSnapshotTenantKey);
    final String hubUrl = hasSnapshot
        ? (extra[_kSnapshotHubUrl] as String? ?? '')
        : await _authStore.readHubUrl();
    final String? tenantKey = hasSnapshot
        ? extra[_kSnapshotTenantKey] as String?
        : await _authStore.readTenantKey();
    if (hubUrl.trim().isEmpty || tenantKey == null || tenantKey.isEmpty) {
      // F1: Hub 未就绪或正切账号 (凭据被档案 gate 扣住) 时
      // 不发请求, 免得新账号流量落到上一个账号的 Hub。
      // cancel 类型不进自动重试, 界面按网络错误提示即可。
      handler.reject(DioException(
        requestOptions: options,
        type: DioExceptionType.cancel,
        error: 'hub not ready for active profile',
      ));
      return;
    }
    options.baseUrl = hubUrl;
    options.headers['X-API-Key'] = tenantKey;
    options.headers['X-Octopus-Client-Version'] = kOctopusClientVersion;
    options.headers['X-Octopus-Sync-Protocol'] = kOctopusSyncProtocol;
    handler.next(options);
  }

  Future<Map<String, dynamic>> get(
    String path, {
    Map<String, dynamic>? queryParameters,
  }) async {
    final dynamic data = await _cachedGetData(
      path,
      queryParameters,
      (Options options, String? etag) async {
        final Options opts = options.copyWith(
          headers: <String, dynamic>{
            ...?options.headers,
            if (etag != null) 'If-None-Match': etag,
          },
          validateStatus: (int? s) =>
              s != null && ((s >= 200 && s < 300) || s == 304),
        );
        final Response<dynamic> response = await _request(
          () => _dio.get<dynamic>(path,
              queryParameters: queryParameters, options: opts),
          retryable: true,
          retryReceiveTimeout: false,
        );
        return (
          data: response.data,
          etag: response.headers.value('etag'),
          notModified: response.statusCode == 304,
        );
      },
    );
    return asJsonMap(data);
  }

  Future<List<dynamic>> getList(
    String path, {
    Map<String, dynamic>? queryParameters,
  }) async {
    return asJsonList(await _getListRaw(path,
        queryParameters: queryParameters));
  }

  /// getList 的原始响应 (不做 asJsonList 兜底): 账本/审计须区分
  /// 错载与真空, 调用方用 parseLedgerRows 严格校验 (B-1)。
  Future<dynamic> _getListRaw(
    String path, {
    Map<String, dynamic>? queryParameters,
  }) async {
    final dynamic data = await _cachedGetData(
      path,
      queryParameters,
      (Options options, String? etag) async {
        final Options opts = options.copyWith(
          headers: <String, dynamic>{
            ...?options.headers,
            if (etag != null) 'If-None-Match': etag,
          },
          validateStatus: (int? s) =>
              s != null && ((s >= 200 && s < 300) || s == 304),
        );
        final Response<dynamic> response = await _request(
          () => _dio.get<dynamic>(path,
              queryParameters: queryParameters, options: opts),
          retryable: true,
          retryReceiveTimeout: false,
        );
        return (
          data: response.data,
          etag: response.headers.value('etag'),
          notModified: response.statusCode == 304,
        );
      },
    );
    return data;
  }

  Future<Map<String, dynamic>> post(
    String path, {
    Object? data,
    bool retryable = false,
  }) async {
    _invalidateGetCache();
    try {
      final Response<dynamic> response = await _request(
        () => _dio.post<dynamic>(path, data: data),
        retryable: retryable,
      );
      return asJsonMap(response.data);
    } finally {
      // Write-complete bump: a GET issued mid-write captured the
      // new generation but may hold pre-write server state.
      _invalidateGetCache();
    }
  }

  Future<Map<String, dynamic>> put(
    String path, {
    Object? data,
    bool retryable = false,
  }) async {
    _invalidateGetCache();
    try {
      final Response<dynamic> response = await _request(
        () => _dio.put<dynamic>(path, data: data),
        retryable: retryable,
      );
      return asJsonMap(response.data);
    } finally {
      // Write-complete bump: a GET issued mid-write captured the
      // new generation but may hold pre-write server state.
      _invalidateGetCache();
    }
  }

  Future<Map<String, dynamic>> patch(
    String path, {
    Object? data,
    bool retryable = false,
  }) async {
    _invalidateGetCache();
    try {
      final Response<dynamic> response = await _request(
        () => _dio.patch<dynamic>(path, data: data),
        retryable: retryable,
      );
      return asJsonMap(response.data);
    } finally {
      // Write-complete bump: a GET issued mid-write captured the
      // new generation but may hold pre-write server state.
      _invalidateGetCache();
    }
  }

  Future<Map<String, dynamic>> delete(
    String path, {
    bool retryable = false,
  }) async {
    _invalidateGetCache();
    try {
      final Response<dynamic> response = await _request(
        () => _dio.delete<dynamic>(path),
        retryable: retryable,
      );
      return asJsonMap(response.data);
    } finally {
      _invalidateGetCache();
    }
  }

  /// B4-R3: bootstrap 是探针, 不是必经之路。单次尝试不重试,
  /// connect/send/receive 全压到短超时; Hub 不可达时探针快速
  /// 失败, 调用方逐区回退单端点, 不被重试链 (退避+长超时) 拖住。
  static const Duration bootstrapProbeTimeout = Duration(seconds: 5);

  /// GET /bootstrap: 首屏四分区一次拿齐; 分区为 null/形状不对
  /// 时该分区返回 null, 调用方回退单端点, 不整包失败。
  Future<BootstrapSnapshot> fetchBootstrap() async {
    final dynamic raw = await _cachedGetData(
      '/bootstrap',
      null,
      (Options options, String? etag) async {
        // #jty691 INM0 fix: bootstrap revalidates like every other
        // polling GET; ignoring the retained etag made the main
        // refresh route never 304.
        final Response<dynamic> response = await _request(
          () => _dio.get<dynamic>(
            '/bootstrap',
            options: Options(
              extra: options.extra,
              headers: <String, dynamic>{
                ...?options.headers,
                if (etag != null) 'If-None-Match': etag,
              },
              validateStatus: (int? s) =>
                  s != null && ((s >= 200 && s < 300) || s == 304),
              connectTimeout: bootstrapProbeTimeout,
              sendTimeout: bootstrapProbeTimeout,
              receiveTimeout: bootstrapProbeTimeout,
            ),
          ),
          retryable: false,
        );
        return (
          data: response.data,
          etag: response.headers.value('etag'),
          notModified: response.statusCode == 304,
        );
      },
    );
    final Map<String, dynamic> data = asJsonMap(raw);
    List<T>? section<T>(String name, T Function(Map<String, dynamic>) parse) {
      try {
        final dynamic raw = data[name];
        if (raw is! List) return null;
        return raw.map((dynamic e) => parse(_asListItem(e))).toList();
      } catch (_swE, _swSt) { logSwallowed('api_client.dart', _swE, _swSt);
        return null;
      }
    }

    final dynamic needs = data['needs_you'];
    return BootstrapSnapshot(
      agents: section<Agent>('agents', Agent.fromJson),
      tasks: section<TaskItem>('tasks', TaskItem.fromJson),
      groupChats: section<GroupChat>('group_chats', GroupChat.fromJson),
      needsYou: needs is Map ? Map<String, dynamic>.from(needs) : null,
    );
  }

  /// Agents 首屏加载 (B4-R3): bootstrap 探针与 listApprovals
  /// 并入同一 Future.wait 并发, 探针失败/超时只让分区为 null,
  /// agents/tasks 再逐区回退单端点 (两区回退彼此并发)。
  /// [probeTimeout] 是探针的等待上限: 到期即按 null 分区回退,
  /// 不等底层请求; 底层单次短超时请求晚到只回填缓存 (代数与
  /// 作用域校验照常), 晚到错误已被 onError 吞掉不外抛。
  Future<AgentsHomeData> loadAgentsHome({
    Duration probeTimeout = bootstrapProbeTimeout,
  }) async {
    Future<BootstrapSnapshot?> probe() {
      return fetchBootstrap()
          .then<BootstrapSnapshot?>(
            (BootstrapSnapshot s) => s,
            onError: (Object _) => null,
          )
          .timeout(probeTimeout, onTimeout: () => null);
    }

    final List<Object?> first = await Future.wait<Object?>(
      <Future<Object?>>[probe(), listApprovals()],
    );
    final BootstrapSnapshot? boot = first[0] as BootstrapSnapshot?;
    final List<Approval> approvals = first[1]! as List<Approval>;
    final List<Object> sections = await Future.wait<Object>(
      <Future<Object>>[
        boot?.agents != null
            ? Future<List<Agent>>.value(boot!.agents)
            : listAgents(),
        boot?.tasks != null
            ? Future<List<TaskItem>>.value(boot!.tasks)
            : listTasks(),
      ],
    );
    return AgentsHomeData(
      agents: sections[0] as List<Agent>,
      tasks: sections[1] as List<TaskItem>,
      approvals: approvals,
    );
  }

  /// 类型化接口: Agents 与连接器。
  Future<List<Agent>> listAgents() async {
    final List<dynamic> data = await getList('/agents');
    return data
        .map((dynamic item) => Agent.fromJson(_asListItem(item)))
        .toList();
  }

  /// 一键连接码: 凭码的 agent 向 Hub 领自己的钥匙 (docs/tunnel-connect.md)。
  Future<Map<String, dynamic>> createConnectCode({
    String agentId = '',
    String name = '',
    String vendor = '',
  }) {
    // 建成员幂等 (已建好的不会重复建), 链路抖动时自动重试,
    // 不再把"请求超时"红字甩给用户手动点。
    return post(
      '/connect-codes',
      data: <String, dynamic>{
        'agent_id': agentId,
        'name': name,
        // 本体产品预填 vendor, redeem 落库 product, Hub 才能按
        // 本体守卫 (禁 API 档冒充, 握手状态) 认它。
        if (vendor.isNotEmpty) 'vendor': vendor,
      },
      retryable: true,
    );
  }

  /// 密钥库 (docs/secret-vault.md): 管理端只见名字与授权名单,
  /// Hub 从不把敏感原文发回来; value 只写不读。
  Future<List<SecretEntry>> listSecrets() async {
    final List<dynamic> data = await getList('/secrets');
    return data
        .map((dynamic item) => SecretEntry.fromJson(_asListItem(item)))
        .toList();
  }

  /// 已保存项的脱敏详情 (#r9bsit): 非密码字段回显, 密码字段只有
  /// 「已设置」标记, Hub 不把密码发回管理端。
  Future<SecretDetail> getSecretDetail(String name) async {
    final Map<String, dynamic> data = await get('/secrets/${_enc(name)}');
    return SecretDetail.fromJson(data);
  }

  /// 新增或更新一条密钥; agentIds 非空时同时替换授权名单,
  /// 传 null 表示保持原授权不变。keepSensitiveFields 为 true 时是
  /// 结构化更新: 表单里留空的密码等敏感字段保留已存值, 改账号
  /// 不用重填密码 (#r9bsit)。
  /// validityTouched 为 true 时才带 validity_days: 正整数 = 从这次
  /// 保存起重新计时, null = 永不过期; 不带则保持原计时不变。
  Future<SecretEntry> putSecret({
    required String name,
    required String value,
    List<String>? agentIds,
    bool keepSensitiveFields = false,
    int? validityDays,
    bool validityTouched = false,
  }) async {
    final Map<String, dynamic> data = await post(
      '/secrets',
      data: <String, dynamic>{
        'name': name,
        'value': value,
        if (agentIds != null) 'agent_ids': agentIds,
        if (keepSensitiveFields) 'keep_sensitive_fields': true,
        if (validityTouched) 'validity_days': validityDays,
      },
    );
    return SecretEntry.fromJson(data);
  }

  /// 只改有效期不重填密钥值: 正整数重新计时, null 永不过期。
  Future<SecretEntry> setSecretExpiry(
    String name,
    int? validityDays,
  ) async {
    final Map<String, dynamic> data = await put(
      '/secrets/${_enc(name)}/expiry',
      data: <String, dynamic>{'validity_days': validityDays},
    );
    return SecretEntry.fromJson(data);
  }

  /// 领到期提醒 (到期前 7/3/1 天各一条, 每条只发一次)。
  /// 旧版 Hub 没有这个接口时返回空, 不挡密钥页加载。
  Future<List<SecretExpiryReminder>> fetchSecretExpiryReminders() async {
    try {
      final Map<String, dynamic> data =
          await get('/secrets/expiry/reminders');
      final Object? raw = data['reminders'];
      if (raw is! List) return const <SecretExpiryReminder>[];
      return raw
          .whereType<Map<String, dynamic>>()
          .map(SecretExpiryReminder.fromJson)
          .toList();
    } catch (_swE, _swSt) { logSwallowed('api_client.dart', _swE, _swSt);
      return const <SecretExpiryReminder>[];
    }
  }

  Future<SecretEntry> setSecretGrants(
    String name,
    List<String> agentIds,
  ) async {
    final Map<String, dynamic> data = await put(
      '/secrets/${_enc(name)}/grants',
      data: <String, dynamic>{'agent_ids': agentIds},
    );
    return SecretEntry.fromJson(data);
  }

  Future<void> deleteSecret(String name) async {
    await delete('/secrets/${_enc(name)}');
  }

  Future<List<Connector>> listConnectors() async {
    final List<dynamic> data = await getList('/connectors');
    return data
        .map((dynamic item) => Connector.fromJson(_asListItem(item)))
        .toList();
  }

  Future<Connector> createConnector(Map<String, dynamic> body) async {
    final Map<String, dynamic> data = await post('/connectors', data: body);
    return Connector.fromJson(data);
  }

  Future<Connector> enableConnector(String connectorId) async {
    final Map<String, dynamic> data = await post(
      '/connectors/${_enc(connectorId)}/enable',
      data: <String, dynamic>{},
    );
    return Connector.fromJson(data);
  }

  Future<Connector> disableConnector(String connectorId) async {
    final Map<String, dynamic> data = await post(
      '/connectors/${_enc(connectorId)}/disable',
      data: <String, dynamic>{},
    );
    return Connector.fromJson(data);
  }

  Future<Agent> approveAgent(String agentId) async {
    final Map<String, dynamic> data = await post(
      '/agents/${_enc(agentId)}/approve',
      data: <String, dynamic>{},
    );
    return Agent.fromJson(data);
  }

  /// PATCH /agents/{id}: 主人改成员显示名/职责。agent_id 与产品名
  /// 不变, 连接不断; 名字不能为空, 职责可清空。
  Future<Agent> updateAgentProfile(
    String agentId, {
    required String name,
    required String role,
    List<String>? capabilities,
    String? responseTier,
    bool? canDispatch,
  }) async {
    final Map<String, dynamic> data = await patch(
      '/agents/${_enc(agentId)}',
      data: <String, dynamic>{
        'name': name,
        'role': role,
        if (capabilities != null) 'capabilities': capabilities,
        if (responseTier != null) 'response_tier': responseTier,
        if (canDispatch != null) 'can_dispatch': canDispatch,
      },
    );
    return Agent.fromJson(data);
  }

  /// PUT /agents/order: 拖动排序落位后把完整成员顺序存 Hub (#yta086),
  /// 重启与多端都按这个顺序。返回 Hub 排好的完整 id 顺序。
  Future<List<String>> reorderAgents(List<String> agentIds) async {
    final Map<String, dynamic> data = await put(
      '/agents/order',
      data: <String, dynamic>{'agent_ids': agentIds},
    );
    final dynamic ids = data['agent_ids'];
    return ids is List
        ? ids.map((dynamic e) => e.toString()).toList()
        : <String>[];
  }

  /// POST /agents/{id}/disconnect: 主人断开已连接成员 (立即离线,
  /// agent_key 失效, 记审计; 之后发新连接码可连回)。
  /// 旧版云端 Hub 没有这个接口 (路由 404 "Not Found", 2026-12-15
  /// 实测): 回退到旧接口组合 connect/revoke (吊销全部已发 key) +
  /// suspend (暂停成员), 效果等同断开, 轮换 key 不必等 Hub 升级。
  /// 成员不存在的 404 ("agent not found") 不回退, 原样报错。
  Future<Agent> disconnectAgent(String agentId) async {
    try {
      final Map<String, dynamic> data = await post(
        '/agents/${_enc(agentId)}/disconnect',
        data: <String, dynamic>{},
      );
      return Agent.fromJson(data);
    } on ApiException catch (e) {
      if (e.statusCode != 404 || e.message != 'Not Found') rethrow;
      await post(
        '/agents/${_enc(agentId)}/connect/revoke',
        data: <String, dynamic>{},
      );
      return suspendAgent(agentId);
    }
  }

  Future<Agent> suspendAgent(String agentId) async {
    final Map<String, dynamic> data = await post(
      '/agents/${_enc(agentId)}/suspend',
      data: <String, dynamic>{},
    );
    return Agent.fromJson(data);
  }
  /// GET /agents/{id}/subscription: 无记录时 200 且 subscription 为 null,
  /// 原样返回整个响应体 (含顶层 subscription_status), 不当 404 处理。
  Future<Map<String, dynamic>> getAgentSubscription(String agentId) async {
    return get('/agents/${_enc(agentId)}/subscription');
  }

  /// GET /billing/plans: 收款门 enabled + 套餐列表。门关时客户端
  /// 禁用购买按钮; 服务端仍须自校验门与套餐, 不信客户端。
  Future<Map<String, dynamic>> getBillingPlans() async {
    return get('/billing/plans');
  }

  /// POST /billing/checkout-session: 只创建支付会话, 本端不真收款。
  /// 请求体按服务端 CheckoutIn: plan/success_url/cancel_url/
  /// idempotency_key; 回跳址由 Hub https 地址拼, Hub 非 https
  /// fail-closed 不发请求。idempotency_key 按购买尝试持久,
  /// 同尝试重试复用同键防重复会话。
  Future<Map<String, dynamic>> createBillingCheckoutSession(
    String plan,
    String idempotencyKey,
  ) async {
    final String hubUrl = await _authStore.readHubUrl();
    final ({String successUrl, String cancelUrl})? urls =
        billingReturnUrls(hubUrl);
    if (urls == null) {
      throw ApiException(
          statusCode: null, message: tr('Hub 地址非 https, 无法创建支付会话'));
    }
    return post(
      '/billing/checkout-session',
      data: buildCheckoutRequest(
        plan: plan,
        successUrl: urls.successUrl,
        cancelUrl: urls.cancelUrl,
        idempotencyKey: idempotencyKey,
      ),
    );
  }

  /// POST /agents/{id}/identity: 把登录身份 (vendor + SHA-256 账号哈希) 绑到
  /// 该成员当前有效的订阅; 已绑定同一身份时 created 为 false (幂等)。
  Future<Map<String, dynamic>> bindAgentIdentity(
    String agentId,
    String vendor,
    String accountRefHash,
  ) async {
    return post(
      '/agents/${_enc(agentId)}/identity',
      data: <String, dynamic>{'vendor': vendor, 'account_ref_hash': accountRefHash},
    );
  }

  /// GET /agents/{id}/identity: binding 为 null 表示未绑定 (binding_status: none)。
  Future<Map<String, dynamic>> getAgentIdentity(String agentId) async {
    return get('/agents/${_enc(agentId)}/identity');
  }

  /// POST /agents/{id}/identity/release: 解除该成员的身份绑定。
  Future<Map<String, dynamic>> releaseAgentIdentity(String agentId) async {
    return post('/agents/${_enc(agentId)}/identity/release', data: <String, dynamic>{});
  }

  /// GET /agents/{id}/wake: 该成员登记的唤醒邮箱/webhook (密钥不回读)。
  Future<AgentWakeChannel> getAgentWake(String agentId) async {
    final Map<String, dynamic> data = await get('/agents/${_enc(agentId)}/wake');
    return AgentWakeChannel.fromJson(data);
  }

  /// PUT /agents/{id}/wake: 部分更新, 传 null 清除该字段; 不传的字段不动。
  /// webhookSecret 为 null 表示不动现有密钥 (清除 webhook 时 Hub 一并清)。
  Future<AgentWakeChannel> updateAgentWake(
    String agentId, {
    required String? email,
    required String? webhookUrl,
    String? webhookSecret,
  }) async {
    final Map<String, dynamic> data = await put(
      '/agents/${_enc(agentId)}/wake',
      data: <String, dynamic>{
        'email': email,
        'webhook_url': webhookUrl,
        if (webhookSecret != null) 'webhook_secret': webhookSecret,
      },
    );
    return AgentWakeChannel.fromJson(data);
  }

  /// GET /events?since=&limit= (REST 补齐, limit 1-500)。
  Future<Map<String, dynamic>> getEvents({int? since, int? limit}) async {
    final Map<String, dynamic> query = <String, dynamic>{
      if (since != null) 'since': since,
      if (limit != null) 'limit': limit.clamp(1, 500),
    };
    return get('/events', queryParameters: query.isEmpty ? null : query);
  }


  /// 类型化接口: 任务、消息、产出物。
  Future<List<TaskItem>> listTasks({String? groupId}) async {
    // Explicit page size: never rely on the server default (B3).
    final String path = (groupId != null && groupId.isNotEmpty)
        ? '/tasks?limit=200&group_id=${Uri.encodeQueryComponent(groupId)}'
        : '/tasks?limit=200';
    final List<dynamic> data = await getList(path);
    return data
        .map((dynamic item) => TaskItem.fromJson(asJsonMap(item)))
        .toList();
  }

  /// 旧 Hub 无 /tasks/counts 时的负缓存: 404 后本实例不再
  /// 试探, 直接回退全量 list, 免得每次角标刷新双倍请求。
  bool _tasksCountsUnsupported = false;

  /// 任务角标计数 (高延迟优化): GET /tasks/counts 只回计数,
  /// 不再为一个角标拉最近 200 条全量任务。口径与
  /// nav_badge.activeTaskCount 一致 (未归档 submitted/working),
  /// 但服务端数全表, 不受 list 的 200 条截断。旧 Hub 404
  /// 回退 list 客户端计数; 其他错误原样抛, 调用方保留旧值。
  Future<int> activeTaskCount() async {
    if (!_tasksCountsUnsupported) {
      try {
        final Map<String, dynamic> data = await get('/tasks/counts');
        final Object? v = data['active'];
        if (v is num) return v.toInt() < 0 ? 0 : v.toInt();
        throw const ApiException(
            statusCode: null, message: 'tasks counts shape');
      } on ApiException catch (e) {
        if (e.statusCode != 404) rethrow;
        _tasksCountsUnsupported = true;
      }
    }
    final List<TaskItem> tasks = await listTasks();
    return tasks
        .where((TaskItem t) => !t.isArchived)
        .where((TaskItem t) =>
            t.status == 'submitted' || t.status == 'working')
        .length;
  }

  Future<TaskItem> getTask(String id) async {
    final Map<String, dynamic> data = await get('/tasks/${_enc(id)}');
    return TaskItem.fromJson(data);
  }

  Future<TaskItem> createTask(Map<String, dynamic> body) async {
    final Map<String, dynamic> data = await post('/tasks', data: body);
    requestBadgeRefresh();
    return TaskItem.fromJson(data);
  }

  /// #wff3cu: 归档/取消归档/删除 (主人钥匙, Hub 记审计)。
  Future<void> archiveTask(String id, {bool archived = true}) async {
    await post('/tasks/${_enc(id)}/${archived ? 'archive' : 'unarchive'}');
    requestBadgeRefresh();
  }

  Future<void> deleteTask(String id) async {
    await delete('/tasks/${_enc(id)}');
    requestBadgeRefresh();
  }

  Future<void> batchArchiveTasks(List<String> ids,
      {bool archived = true}) async {
    await post('/tasks/batch-archive?archived=$archived',
        data: <String, dynamic>{'task_ids': ids});
    requestBadgeRefresh();
  }

  Future<void> batchDeleteTasks(List<String> ids) async {
    await post('/tasks/batch-delete',
        data: <String, dynamic>{'task_ids': ids});
    requestBadgeRefresh();
  }

  Future<List<TaskMessage>> listTaskMessages(String taskId) async {
    final List<dynamic> data = await getList('/tasks/${_enc(taskId)}/messages');
    return data
        .map((dynamic item) => TaskMessage.fromJson(asJsonMap(item)))
        .toList();
  }

  Future<List<LedgerEntry>> listTaskLedger(String taskId) async {
    final Map<String, dynamic> data = await get('/tasks/${_enc(taskId)}/ledger');
    final dynamic raw = data['ledger'];
    if (raw is! List) return <LedgerEntry>[];
    return raw
        .map((dynamic item) => LedgerEntry.fromJson(asJsonMap(item)))
        .toList();
  }

  /// 派单时间线 (Buildathon #b9f7g0): 账本链 + ACK + 租约/尝试 +
  /// 心跳 + 审计/成本摘要, 一次拉全。
  Future<TaskTimeline> getTaskTimeline(String taskId) async {
    final Map<String, dynamic> data =
        await get('/tasks/${_enc(taskId)}/timeline');
    return TaskTimeline.fromJson(data);
  }

  /// 结果 + 审计页 (Buildathon #b9f7g0 attempt 4): 结果事件 +
  /// 投递结果 + 审计链状态 + 成本三档, 一次拉全。
  Future<TaskAuditPage> getTaskAuditPage(String taskId) async {
    final Map<String, dynamic> data =
        await get('/tasks/${_enc(taskId)}/audit-page');
    return TaskAuditPage.fromJson(data);
  }

  Future<TaskMessage> sendTaskMessage(
      String taskId, Map<String, dynamic> body) async {
    final Map<String, dynamic> data =
        await post('/tasks/${_enc(taskId)}/messages', data: body);
    // Hub 返回 {stored, message}: 解包 message, 否则 message_id 恒空,
    // 乐观气泡没法靠它对账 (#udc1vb)。
    final dynamic message = data['message'];
    return TaskMessage.fromJson(
        message is Map ? asJsonMap(message) : data);
  }

  Future<TaskItem> relayTask(String taskId, Map<String, dynamic> body) async {
    final Map<String, dynamic> data =
        await post('/tasks/${_enc(taskId)}/relay', data: body);
    requestBadgeRefresh();
    return TaskItem.fromJson(data);
  }

  Future<TaskItem> setTaskStatus(
      String taskId, Map<String, dynamic> body) async {
    final Map<String, dynamic> data =
        await post('/tasks/${_enc(taskId)}/status', data: body);
    requestBadgeRefresh();
    return TaskItem.fromJson(data);
  }

  Future<List<ArtifactMeta>> listTaskArtifacts(String taskId) async {
    final List<dynamic> data = await getList('/tasks/${_enc(taskId)}/artifacts');
    return data
        .map((dynamic item) => ArtifactMeta.fromJson(asJsonMap(item)))
        .toList();
  }

  Future<Map<String, dynamic>> readTaskArtifact(
      String taskId, String artifactId) async {
    return get('/tasks/${_enc(taskId)}/artifacts/${_enc(artifactId)}');
  }

  /// POST /tasks/{id}/artifacts (201): body {content_type, total_size}。
  Future<Map<String, dynamic>> createTaskArtifact(
      String taskId, Map<String, dynamic> body) async {
    return post('/tasks/${_enc(taskId)}/artifacts', data: body);
  }

  /// POST /tasks/{id}/artifacts/{artifact_id}/chunks:
  /// body {index, sha256, size, lastChunk, content_type, data(base64)}。
  Future<Map<String, dynamic>> uploadTaskArtifactChunk(
      String taskId, String artifactId, Map<String, dynamic> body) async {
    return post(
      '/tasks/${_enc(taskId)}/artifacts/${_enc(artifactId)}/chunks',
      data: body,
    );
  }

  /// POST /tasks/{id}/artifacts/{artifact_id}/complete。
  Future<Map<String, dynamic>> completeTaskArtifact(
      String taskId, String artifactId) async {
    return post(
      '/tasks/${_enc(taskId)}/artifacts/${_enc(artifactId)}/complete',
      data: <String, dynamic>{},
    );
  }

  /// 共享文件库: GET /files (列表 + 已用额度 + Hub 上限)。
  Future<SharedFilesSnapshot> listSharedFiles({String? projectId}) async {
    final Map<String, dynamic> data = await get('/files',
        queryParameters: <String, dynamic>{
          if (projectId != null && projectId.isNotEmpty)
            'project_id': projectId,
        });
    return SharedFilesSnapshot.fromJson(data);
  }

  /// POST /files?name=<文件名>: 原始字节直传 (无 multipart)。
  /// 上限 (单文件 25 MiB / 租户 500 MiB / 1000 个 / 类型白名单) 由 Hub
  /// 强制, 超限返回中文 detail, 经 _mapError 原样展示。
  Future<SharedFile> uploadSharedFile({
    required String name,
    required Uint8List bytes,
    required String contentType,
    String? projectId,
  }) async {
    _invalidateGetCache();
    try {
      final Response<dynamic> response = await _request(
        () => _dio.post<dynamic>(
          '/files',
          queryParameters: <String, dynamic>{
            'name': name,
            if (projectId != null && projectId.isNotEmpty)
              'project_id': projectId,
          },
          data: Stream<List<int>>.fromIterable(<List<int>>[bytes]),
          options: Options(
            headers: <String, dynamic>{
              Headers.contentLengthHeader: bytes.length,
            },
            contentType: contentType,
          ),
        ),
      );
      return SharedFile.fromJson(asJsonMap(response.data));
    } finally {
      // B2-R3c: completion advance in finally, same as
      // deleteSharedFile. An upload that throws may still have
      // been accepted server-side; a GET issued mid-upload must
      // not keep serving pre-upload state after the failure.
      _invalidateGetCache();
    }
  }

  /// POST /files/url: 网页材料按 URL 导入 (Hub 只存链接不抓取)。
  Future<SharedFile> importWebMaterial({
    required String url,
    String title = '',
    String? projectId,
  }) async {
    final Map<String, dynamic> data = await post(
      '/files/url',
      data: <String, dynamic>{
        'url': url,
        'title': title,
        if (projectId != null && projectId.isNotEmpty)
          'project_id': projectId,
      },
    );
    return SharedFile.fromJson(data);
  }

  /// GET /files/{id}/download: 按 id 下载原始字节。
  Future<Uint8List> downloadSharedFile(String fileId) async {
    final Response<dynamic> response = await _request(
      () => _dio.get<dynamic>(
        '/files/${_enc(fileId)}/download',
        options: Options(responseType: ResponseType.bytes),
      ),
      // 下载是字节数最大的响应, 中继截断概率最高; GET 幂等,
      // bytes 重放安全, 与 get() 同等重试 (PR #219 复核 F1)。
      retryable: true,
    );
    final dynamic data = response.data;
    if (data is Uint8List) return data;
    if (data is List<int>) return Uint8List.fromList(data);
    throw ApiException(
      statusCode: null,
      code: 'bad_format',
      message: tr('Hub 返回的文件内容格式错误, 请稍后重试'),
    );
  }

  /// DELETE /files/{id}: 删元数据 + 字节。
  Future<void> deleteSharedFile(String fileId) async {
    _invalidateGetCache();
    try {
      await _request(
        () => _dio.delete<dynamic>('/files/${_enc(fileId)}'),
      );
    } finally {
      _invalidateGetCache();
    }
  }

  /// 共享记忆库 (docs/shared-memory.md): 程序端用租户 key 管理三层;
  /// agent 用自己的 key 只见共享层 + 自己的私有/临时。
  Future<List<MemoryEntry>> listMemories({
    String layer = '',
    String query = '',
    bool includeArchived = false,
  }) async {
    final Map<String, dynamic> data = await get(
      '/memories',
      queryParameters: <String, dynamic>{
        if (layer.isNotEmpty) 'layer': layer,
        if (query.isNotEmpty) 'q': query,
        if (includeArchived) 'include_archived': true,
      },
    );
    final dynamic raw = data['memories'];
    if (raw is! List) return const <MemoryEntry>[];
    return raw
        .map((dynamic item) => MemoryEntry.fromJson(asJsonMap(item)))
        .where((MemoryEntry entry) => entry.memoryId.isNotEmpty)
        .toList();
  }

  Future<MemoryEntry> createMemory(Map<String, dynamic> body) async {
    return MemoryEntry.fromJson(await post('/memories', data: body));
  }

  /// 批量导入: items 或 markdown (按标题拆条), 同层同名幂等。
  Future<Map<String, dynamic>> importMemories(
    Map<String, dynamic> body,
  ) async {
    return post('/memories/import', data: body);
  }

  /// 导出全部可见记忆 (items + markdown), 可回导 GitHub。
  Future<Map<String, dynamic>> exportMemories({String layer = ''}) async {
    return get(
      '/memories/export',
      queryParameters: <String, dynamic>{
        if (layer.isNotEmpty) 'layer': layer,
      },
    );
  }

  Future<MemoryEntry> updateMemory(
    String memoryId,
    Map<String, dynamic> body,
  ) async {
    return MemoryEntry.fromJson(
      await patch('/memories/${_enc(memoryId)}', data: body),
    );
  }

  Future<void> deleteMemory(String memoryId) async {
    await delete('/memories/${_enc(memoryId)}');
  }

  /// 确认一条待确认的共享写入 (agent 触碰共享层的写入都排队)。
  Future<MemoryEntry> confirmMemory(String memoryId) async {
    return MemoryEntry.fromJson(
      await post('/memories/${_enc(memoryId)}/confirm',
          data: <String, dynamic>{}),
    );
  }

  /// 拒绝一条待确认的共享写入: 编辑恢复提交前状态, 新建标 rejected。
  Future<MemoryEntry> rejectMemory(String memoryId) async {
    return MemoryEntry.fromJson(
      await post('/memories/${_enc(memoryId)}/reject',
          data: <String, dynamic>{}),
    );
  }

  /// 撤销最近一次已生效写入 (链顺序); 撤销新建时条目消失,
  /// 返回里带 deleted=true, 所以回原始 Map 不解析成条目。
  Future<Map<String, dynamic>> undoMemory(String memoryId) async {
    return post('/memories/${_enc(memoryId)}/undo',
        data: <String, dynamic>{});
  }

  /// 类型化接口: 审批与预算。
  Future<List<Approval>> listApprovals({String? status, int limit = 200, int offset = 0}) async {
    final String q = status == null
        ? '?limit=$limit&offset=$offset'
        : '?status=${Uri.encodeQueryComponent(status)}&limit=$limit&offset=$offset';
    final List<dynamic> data = await getList('/approvals$q');
    return data
        .map((dynamic item) => Approval.fromJson(asJsonMap(item)))
        .toList();
  }

  Future<int> pendingApprovalCount() async {
    final Map<String, dynamic> data = await get('/approvals/counts');
    final Object? v = data['pending'];
    return v is num ? v.toInt() : 0;
  }

  Future<Approval> createApproval(Map<String, dynamic> body) async {
    final Map<String, dynamic> data = await post(
      '/approvals',
      data: body,
    );
    requestBadgeRefresh();
    return Approval.fromJson(data);
  }

  Future<Approval> getApproval(String approvalId) async {
    final Map<String, dynamic> data = await get('/approvals/${_enc(approvalId)}');
    return Approval.fromJson(data);
  }

  Future<Approval> approveApproval(String approvalId, String reason) async {
    final Map<String, dynamic> data = await post(
      '/approvals/${_enc(approvalId)}/approve',
      data: <String, dynamic>{'reason': reason},
    );
    requestBadgeRefresh();
    return Approval.fromJson(data);
  }

  /// 一键批准例行权限: 服务端一请求批量批准 (操作卡/预算/工作流
  /// 不进批量)。返回 {approved, remaining_pending}。老 Hub 无此
  /// 端点时抛 404 ApiException, 调用方回退逐条批准。
  Future<Map<String, dynamic>> approveAllRoutineApprovals() async {
    final Map<String, dynamic> data =
        await post('/approvals/approve-all-routine',
            data: <String, dynamic>{});
    requestBadgeRefresh();
    return data;
  }

  Future<Approval> denyApproval(String approvalId, String reason) async {
    final Map<String, dynamic> data = await post(
      '/approvals/${_enc(approvalId)}/deny',
      data: <String, dynamic>{'reason': reason},
    );
    requestBadgeRefresh();
    return Approval.fromJson(data);
  }

  /// 始终允许: 批准这一项并给同一申请人+动作类型设持久授权。
  Future<Approval> alwaysAllowApproval(String approvalId) async {
    final Map<String, dynamic> data = await post(
      '/approvals/${_enc(approvalId)}/always-allow',
      data: <String, dynamic>{},
    );
    return Approval.fromJson(asJsonMap(data['approval']));
  }

  /// 始终允许授权列表。老 Hub 没有这条路由 (404) 时返回空,
  /// 权限页照常显示其余内容。
  Future<List<ApprovalGrant>> listApprovalGrants() async {
    try {
      final Map<String, dynamic> data = await get('/approval-grants');
      final List<dynamic> grants =
          data['grants'] is List ? data['grants'] as List<dynamic> : <dynamic>[];
      return grants
          .map((dynamic item) => ApprovalGrant.fromJson(asJsonMap(item)))
          .toList();
    } on ApiException catch (e) {
      if (e.statusCode == 404) return <ApprovalGrant>[];
      rethrow;
    }
  }

  Future<void> revokeApprovalGrant(String grantId) async {
    await delete('/approval-grants/${_enc(grantId)}');
  }

  /// P0 舰队协调: 心跳表、租约、待审任务、操作卡 (GET /fleet/board)。
  /// 老 Hub 没有这条路由 (404) 时返回 oldHub (新字段全 missing,
  /// 五视图显未知不显 0, B7), 页面照常显示其余内容。
  /// 服务端时间锚 (B6): 优先响应 server_time 字段, 其次 Date 头;
  /// 都没有则 serverTime=null, 页面降级设备时钟并明示未校准。
  Future<FleetBoard> getFleetBoard() async {
    try {
      final dynamic raw = await _cachedGetData(
        '/fleet/board',
        null,
        (Options options, String? etag) async {
          final Options opts = options.copyWith(
            headers: <String, dynamic>{
              ...?options.headers,
              if (etag != null) 'If-None-Match': etag,
            },
            validateStatus: (int? s) =>
                s != null && ((s >= 200 && s < 300) || s == 304),
          );
          final Response<dynamic> response = await _request(
            () => _dio.get<dynamic>('/fleet/board', options: opts),
            retryable: true,
            retryReceiveTimeout: false,
          );
          return (
            data: <String, dynamic>{
              '_board': response.data,
              '_date_header': response.headers.value('date'),
            },
            etag: response.headers.value('etag'),
            notModified: response.statusCode == 304,
          );
        },
      );
      final Map<String, dynamic> wrapped = asJsonMap(raw);
      final FleetBoard board =
          FleetBoard.fromJson(asJsonMap(wrapped['_board']));
      if (board.serverTime != null) return board;
      final Object? dateHeader = wrapped['_date_header'];
      DateTime? serverTime;
      if (dateHeader is String && dateHeader.isNotEmpty) {
        try {
          serverTime = HttpDate.parse(dateHeader).toUtc();
        } catch (_swE, _swSt) { logSwallowed('api_client.dart', _swE, _swSt);
          serverTime = null;
        }
      }
      return serverTime == null
          ? board
          : board.copyWith(serverTime: serverTime);
    } on ApiException catch (e) {
      if (e.statusCode == 404) return FleetBoard.oldHub;
      rethrow;
    }
  }

  /// 待主人决定决议 (taskflow 第 3 步 B4): POST
  /// /fleet/questions/{id}/resolve, body {option} (选项键)。
  /// 后端只有 Q 指定的 principal 可答 (resolver=user 时 tenant
  /// key 即主人本人, 本 app 正是 tenant 身份), first-answer-wins:
  /// 已决议再答报错 already resolved, 调用方刷新 board 不弹窗。
  /// 老 Hub 无此路由 404, 调用方禁用选项只读呈现。
  Future<Map<String, dynamic>> resolveFleetQuestion(
      String questionId, String option) {
    return post('/fleet/questions/${_enc(questionId)}/resolve',
        data: <String, dynamic>{'option': option});
  }

  /// 未回清单 (B8): GET /fleet/named-acks?state=open。前端是
  /// tenant 身份查全部, 不传 named_for 不冒充 agent; 403 原样抛,
  /// 抽屉显无权不显空清单。只读: 本类故意没有 ack/void 方法
  /// (ack 只认 agent key 本人, 前端代 ack 禁止)。
  Future<List<FleetNamedAck>> listNamedAcks() async {
    final Map<String, dynamic> data = await get('/fleet/named-acks',
        queryParameters: <String, dynamic>{'state': 'open'});
    final Object? raw = data['named_acks'];
    if (raw is! List) return const <FleetNamedAck>[];
    return raw
        .whereType<Map>()
        .map((Map e) => FleetNamedAck.fromJson(asJsonMap(e)))
        .toList();
  }

  /// 新建任务卡 (POST /fleet/tasks, tenant admin)。
  Future<Map<String, dynamic>> createFleetTask({
    required String taskId,
    required String title,
    String? hubTaskId,
    String? assignee,
    String? reviewer,
    String acceptance = '',
  }) {
    return post('/fleet/tasks', data: <String, dynamic>{
      'task_id': taskId,
      'title': title,
      if (hubTaskId != null && hubTaskId.isNotEmpty) 'hub_task_id': hubTaskId,
      if (assignee != null && assignee.isNotEmpty) 'assignee': assignee,
      if (reviewer != null && reviewer.isNotEmpty) 'reviewer': reviewer,
      if (acceptance.isNotEmpty) 'acceptance': acceptance,
    });
  }

  Future<Map<String, dynamic>> reviewFleetTask(String taskId, bool accept) {
    return post('/fleet/tasks/${_enc(taskId)}/review',
        data: <String, dynamic>{'accept': accept});
  }

  Future<BudgetSummary> getBudgetSummary(String tenantId) async {
    final Map<String, dynamic> data = await get('/budgets/${_enc(tenantId)}');
    return BudgetSummary.fromJson(data);
  }

  Future<Map<String, dynamic>> listBudgetEvents(String tenantId) async {
    return get('/budgets/${_enc(tenantId)}/events');
  }

  /// 成本账三档汇总: 每成员 Hub 实测 / 自报未核 / 订阅固定,
  /// 额度剩余与单均成本, 便宜在前 (docs/cost-ledger.md)。
  Future<Map<String, dynamic>> getCostSummary() async {
    return get('/costs/summary');
  }

  /// GET /costs: 成本流水 (最近 200 条, Hub 按时间倒序)。
  Future<List<Map<String, dynamic>>> listCostEntries() async {
    final Map<String, dynamic> data = await get('/costs');
    // B-1: entries 错载抛错显失败, 不当暂无流水; 非 Map 条目同理。
    return parseLedgerRows(data['entries']);
  }

  /// GET /audit: 本租户全局审计列表 (最近 limit 条, 倒序)。
  Future<List<Map<String, dynamic>>> listAuditEntries(
      {int limit = 100}) async {
    final dynamic data =
        await _getListRaw('/audit?limit=${limit.clamp(1, 1000)}');
    return parseLedgerRows(data);
  }

  /// GET /quota: 派活前额度 (剩余/已用/周期/能不能接活) + 能力标签。
  Future<Map<String, dynamic>> getQuota() async {
    return get('/quota');
  }

  /// GET /dispatch/quota: #303 官方额度快照 (卡4 显示层唯一数据源)。
  /// #303 合入前的 Hub 无此接口会 404, 调用方失败时保持无显示。
  Future<Map<String, dynamic>> getDispatchQuota() async {
    return get('/dispatch/quota');
  }

  /// 已读未读收件箱 (#lag7yd): Hub 按消息粒度存已读, 多端同步。
  Future<Map<String, dynamic>> getUnread() => get('/inbox/unread');

  Future<Map<String, dynamic>> markRead(String agentId) async {
    final Map<String, dynamic> data =
        await post('/inbox/read',
            data: <String, dynamic>{'agent_id': agentId});
    requestBadgeRefresh();
    return data;
  }

  Future<Map<String, dynamic>> markUnread(String agentId) async {
    final Map<String, dynamic> data = await post('/inbox/unread',
        data: <String, dynamic>{'agent_id': agentId});
    requestBadgeRefresh();
    return data;
  }

  Future<void> setBudgetLimit(
      String tenantId, int limitCents, String approvalId) async {
    await put(
      '/budgets/${_enc(tenantId)}/limit',
      data: <String, dynamic>{
        'limit_cents': limitCents,
        'approval_id': approvalId,
      },
    );
  }

  /// 类型化接口: 工作流 (workflow-spec-v0.1)。只读查询 + 新建运行; 推进、
  /// 验收、预算护栏全在 Hub, 客户端不持有任何密钥。
  Future<List<WorkflowTemplate>> listWorkflows() async {
    final List<dynamic> data = await getList('/workflows');
    return data
        .map((dynamic item) => WorkflowTemplate.fromJson(_asListItem(item)))
        .toList();
  }

  /// POST /workflows/templates: 一键添加/导入用户模板 JSON, 坏格式 Hub 拒绝。
  Future<WorkflowTemplate> addWorkflowTemplate(
      Map<String, dynamic> body) async {
    final Map<String, dynamic> data =
        await post('/workflows/templates', data: body);
    return WorkflowTemplate.fromJson(data);
  }

  Future<void> deleteWorkflowTemplate(String workflowId) async {
    await delete('/workflows/${_enc(workflowId)}');
  }

  Future<List<WorkflowRun>> listWorkflowRuns() async {
    final List<dynamic> data = await getList('/workflow-runs');
    return data
        .map((dynamic item) => WorkflowRun.fromJson(_asListItem(item)))
        .toList();
  }

  Future<WorkflowRun> getWorkflowRun(String runId) async {
    final Map<String, dynamic> data =
        await get('/workflow-runs/${_enc(runId)}');
    return WorkflowRun.fromJson(data);
  }

  /// POST /workflows/{id}/runs: body {goal, agents{role: agent_id},
  /// client_idempotency_key}; 同一幂等键重发返回同一个 run, 不会建第二个。
  Future<WorkflowRun> createWorkflowRun(
      String workflowId, Map<String, dynamic> body) async {
    final Map<String, dynamic> data =
        await post('/workflows/${_enc(workflowId)}/runs', data: body);
    return WorkflowRun.fromJson(data);
  }

  /// 类型化接口: 群聊 v0.1 (docs/group-chat-spec-v0.1.md §3.1)。动作一律
  /// POST 子路径, 只用现有 get/post, 不引入 PATCH/DELETE; 全走租户密钥。
  Future<List<GroupChat>> listGroupChats() async {
    final List<dynamic> data = await getList('/group-chats');
    return data
        .map((dynamic item) => GroupChat.fromJson(_asListItem(item)))
        .toList();
  }

  Future<GroupChat> getGroupChat(String chatId) async {
    final Map<String, dynamic> data = await get('/group-chats/${_enc(chatId)}');
    return GroupChat.fromJson(data);
  }

  /// POST /group-chats: 同一 [clientIdempotencyKey] 重发返回原群 (stored=false)。
  Future<GroupChat> createGroupChat({
    String? name,
    required List<String> agentIds,
    required String clientIdempotencyKey,
  }) async {
    final Map<String, dynamic> data = await post('/group-chats', data: <String, dynamic>{
      if (name != null && name.trim().isNotEmpty) 'name': name.trim(),
      'agent_ids': agentIds,
      'client_idempotency_key': clientIdempotencyKey,
    });
    return GroupChat.fromJson(data);
  }

  Future<GroupChat> renameGroupChat(String chatId, String name) async {
    final Map<String, dynamic> data = await post(
      '/group-chats/${_enc(chatId)}/rename',
      data: <String, dynamic>{'name': name},
    );
    return GroupChat.fromJson(data);
  }

  Future<GroupChat> pinGroupChat(String chatId) async {
    final Map<String, dynamic> data = await post(
      '/group-chats/${_enc(chatId)}/pin',
      data: <String, dynamic>{},
    );
    return GroupChat.fromJson(data);
  }

  Future<GroupChat> unpinGroupChat(String chatId) async {
    final Map<String, dynamic> data = await post(
      '/group-chats/${_enc(chatId)}/unpin',
      data: <String, dynamic>{},
    );
    return GroupChat.fromJson(data);
  }

  Future<GroupChat> addGroupChatMember(String chatId, String agentId) async {
    final Map<String, dynamic> data = await post(
      '/group-chats/${_enc(chatId)}/members',
      data: <String, dynamic>{'agent_id': agentId},
    );
    return GroupChat.fromJson(data);
  }

  Future<GroupChat> removeGroupChatMember(String chatId, String agentId) async {
    final Map<String, dynamic> data = await post(
      '/group-chats/${_enc(chatId)}/members/${_enc(agentId)}/remove',
      data: <String, dynamic>{},
    );
    return GroupChat.fromJson(data);
  }

  /// 软删; [cancelOpenTasks] 默认 false (未完成的群任务继续跑)。
  Future<Map<String, dynamic>> deleteGroupChat(
    String chatId, {
    bool cancelOpenTasks = false,
  }) async {
    return post(
      '/group-chats/${_enc(chatId)}/delete',
      data: <String, dynamic>{'cancel_open_tasks': cancelOpenTasks},
    );
  }

  /// 发群消息: 不带 [mentions] = 投给全部现成员; 带 = 只投被 @ 的成员。
  Future<GroupMessageSendResult> sendGroupMessage(
    String chatId, {
    required String text,
    List<String>? mentions,
    required String clientIdempotencyKey,
  }) async {
    final Map<String, dynamic> data = await post(
      '/group-chats/${_enc(chatId)}/messages',
      data: <String, dynamic>{
        'text': text,
        if (mentions != null && mentions.isNotEmpty) 'mentions': mentions,
        'client_idempotency_key': clientIdempotencyKey,
      },
    );
    return GroupMessageSendResult.fromJson(data);
  }

  Future<List<GroupTimelineEntry>> getGroupTimeline(
    String chatId, {
    int? limit,
  }) async {
    final Map<String, dynamic> data = await get(
      '/group-chats/${_enc(chatId)}/timeline',
      // Explicit limit (default 50): truncation stays visible via
      // the contract fields instead of silent server defaults (B3).
      queryParameters: <String, dynamic>{
        'limit': (limit ?? 50).clamp(1, 500),
      },
    );
    final dynamic entries = data['entries'];
    if (entries is! List) return <GroupTimelineEntry>[];
    return entries
        .map((dynamic item) => GroupTimelineEntry.fromJson(asJsonMap(item)))
        .toList();
  }

  Future<List<GroupFile>> listGroupFiles(String chatId) async {
    final List<dynamic> data = await getList('/group-chats/${_enc(chatId)}/files');
    return data
        .map((dynamic item) => GroupFile.fromJson(_asListItem(item)))
        .toList();
  }

  /// 转交 (只由主人在群里发起, 规则沿用 /tasks/{id}/relay)。
  Future<Map<String, dynamic>> createGroupHandoff(
    String chatId, {
    required String fromTaskId,
    required String toAgentId,
    String? note,
    required String clientIdempotencyKey,
  }) async {
    return post(
      '/group-chats/${_enc(chatId)}/handoffs',
      data: <String, dynamic>{
        'from_task_id': fromTaskId,
        'to_agent_id': toAgentId,
        if (note != null && note.trim().isNotEmpty) 'note': note.trim(),
        'client_idempotency_key': clientIdempotencyKey,
      },
    );
  }

  /// 全局看板 (PR #217): 双区读写与置顶。
  Future<BlackboardData> listBlackboard({
    int limit = 30,
    bool pinnedOnly = false,
    String? projectId,
  }) async {
    final String pid = (projectId ?? '').trim();
    final Map<String, dynamic> data = await get(
      '/blackboard',
      queryParameters: <String, dynamic>{
        'limit': limit.clamp(1, 100),
        if (pinnedOnly) 'pinned_only': true,
        if (pid.isNotEmpty) 'project_id': pid,
      },
    );
    return BlackboardData.fromJson(data);
  }

  Future<Map<String, dynamic>> createBlackboardPost({
    String title = '',
    required String content,
    String kind = 'fact',
    List<String> mentions = const <String>[],
    bool pinned = false,
    String? taskId,
    String? projectId,
    bool notifyMentioned = true,
    String? clientIdempotencyKey,
  }) async {
    final String pid = (projectId ?? '').trim();
    return post(
      '/blackboard',
      data: <String, dynamic>{
        if (title.trim().isNotEmpty) 'title': title.trim(),
        'content': content,
        'kind': kind,
        if (mentions.isNotEmpty) 'mentions': mentions,
        'pinned': pinned,
        if (taskId != null && taskId.isNotEmpty) 'task_id': taskId,
        if (pid.isNotEmpty) 'project_id': pid,
        'notify_mentioned': notifyMentioned,
        if (clientIdempotencyKey != null && clientIdempotencyKey.isNotEmpty)
          'client_idempotency_key': clientIdempotencyKey,
      },
    );
  }

  /// 自定义项目与项目成员 (GET/POST/PATCH/DELETE /projects)。
  Future<List<ProjectItem>> listProjects({bool includeArchived = false}) async {
    final Map<String, dynamic> data = await get(
      '/projects',
      queryParameters: includeArchived
          ? <String, dynamic>{'include_archived': true}
          : null,
    );
    final dynamic raw = data['projects'];
    if (raw is! List) return const <ProjectItem>[];
    return raw
        .map((dynamic item) => ProjectItem.fromJson(_asListItem(item)))
        .where((ProjectItem p) => p.projectId.isNotEmpty)
        .toList();
  }

  Future<ProjectItem> createProject({
    required String name,
    String description = '',
    List<String> agentIds = const <String>[],
  }) async {
    final Map<String, dynamic> data = await post(
      '/projects',
      data: <String, dynamic>{
        'name': name.trim(),
        'description': description.trim(),
        'agent_ids': agentIds,
      },
    );
    return ProjectItem.fromJson(data);
  }

  Future<ProjectItem> updateProject(
    String projectId, {
    String? name,
    String? description,
    bool? archived,
    List<String>? agentIds,
  }) async {
    final Map<String, dynamic> data = await patch(
      '/projects/${_enc(projectId)}',
      data: <String, dynamic>{
        if (name != null) 'name': name.trim(),
        if (description != null) 'description': description.trim(),
        if (archived != null) 'archived': archived,
        if (agentIds != null) 'agent_ids': agentIds,
      },
    );
    return ProjectItem.fromJson(data);
  }

  /// PUT /projects/order: 项目标签拖动落位后把顺序存 Hub,
  /// 重启与多端都按这个顺序。返回 Hub 排好的完整 id 顺序。
  Future<List<String>> reorderProjects(List<String> projectIds) async {
    final Map<String, dynamic> data = await put(
      '/projects/order',
      data: <String, dynamic>{'project_ids': projectIds},
    );
    final dynamic ids = data['project_ids'];
    return ids is List
        ? ids.map((dynamic e) => e.toString()).toList()
        : <String>[];
  }

  Future<void> deleteProject(String projectId) async {
    await delete('/projects/${_enc(projectId)}');
  }

  Future<BlackboardPost> pinBlackboardPost(
    String postId, {
    required bool pinned,
  }) async {
    final Map<String, dynamic> data = await patch(
      '/blackboard/${_enc(postId)}/pin',
      data: <String, dynamic>{'pinned': pinned},
    );
    return BlackboardPost.fromJson(data);
  }

  /// Skillpedia 内嵌页: 只走 Hub 已有 /skills/* 端点 (X-API-Key 由
  /// _onRequest 自动带, agent key / 租户 key 均可), 不直连 Skillpedia
  /// 网站, agent 侧接口 (MCP search_skills / get_skill) 不动。
  Future<SkillIndexStatus> getSkillpediaStatus({bool check = false}) async {
    final Map<String, dynamic> data = await get(
      '/skills/status',
      queryParameters: check ? <String, dynamic>{'check': true} : null,
    );
    return SkillIndexStatus.fromJson(data);
  }

  /// GET /skills/auto-recommend: 自动推荐勾选状态 (默认关)。
  Future<bool> getAutoRecommend() async {
    final Map<String, dynamic> data = await get('/skills/auto-recommend');
    return data['enabled'] == true;
  }

  /// PUT /skills/auto-recommend: 保存勾选; 勾选才自动推荐技能
  /// (含危险技能, 推荐时带警告标注), 不勾选不自动推荐。
  Future<bool> setAutoRecommend(bool enabled) async {
    final Map<String, dynamic> data = await put(
      '/skills/auto-recommend',
      data: <String, dynamic>{'enabled': enabled},
    );
    return data['enabled'] == true;
  }

  /// POST /skills/refresh: 手动查新 (Hub 条件请求, 失败保留旧清单)。
  Future<SkillIndexStatus> refreshSkillpedia() async {
    final Map<String, dynamic> data = await post('/skills/refresh');
    return SkillIndexStatus.fromJson(data);
  }

  /// GET /skills/search?q=&category=&limit= (limit 1-100)。
  Future<SkillSearchResult> searchSkills({
    String query = '',
    String? category,
    int limit = 30,
  }) async {
    final String cat = (category ?? '').trim();
    final Map<String, dynamic> data = await get(
      '/skills/search',
      queryParameters: <String, dynamic>{
        'q': query.trim(),
        if (cat.isNotEmpty) 'category': cat,
        'limit': limit.clamp(1, 100),
      },
    );
    return SkillSearchResult.fromJson(data);
  }

  /// GET /skills/{slug}: 取技能全文 (Hub 侧缓存 + 完整性校验)。
  Future<SkillDetail> getSkill(String slug) async {
    final Map<String, dynamic> data = await get('/skills/${_enc(slug)}');
    return SkillDetail.fromJson(data);
  }

  /// POST /skills/{slug}/install: 一键安装 (租户 key)。
  /// allAgents=true 装到全舰队 (一处配置全舰队生效), 否则须给 agentId。
  /// 危险等级未 acknowledgeRisk 时 Hub 409 拦截, 错误原样抛给界面。
  Future<List<SkillInstallRecord>> installSkill(
    String slug, {
    String? agentId,
    bool allAgents = false,
    bool acknowledgeRisk = false,
  }) async {
    final Map<String, dynamic> data = await post(
      '/skills/${_enc(slug)}/install',
      data: <String, dynamic>{
        if (agentId != null && agentId.isNotEmpty) 'agent_id': agentId,
        'all_agents': allAgents,
        'acknowledge_risk': acknowledgeRisk,
      },
    );
    return asJsonList(data['installs'])
        .map((dynamic e) => SkillInstallRecord.fromJson(asJsonMap(e)))
        .toList();
  }

  /// GET /skills/installed: 已安装清单 (界面标「已装」用)。
  Future<List<SkillInstallRecord>> listInstalledSkills() async {
    final Map<String, dynamic> data = await get('/skills/installed');
    return asJsonList(data['installs'])
        .map((dynamic e) => SkillInstallRecord.fromJson(asJsonMap(e)))
        .toList();
  }

  /// GET /search?q=&types=&limit=: 全局搜索任务 (标题+正文)、任务
  /// 消息、群聊消息、共享文件 (按文件名)。limit 是每类上限 (1-100)。
  Future<GlobalSearchResult> globalSearch({
    required String query,
    List<String>? types,
    int limit = 20,
  }) async {
    final Map<String, dynamic> data = await get(
      '/search',
      queryParameters: <String, dynamic>{
        'q': query.trim(),
        if (types != null && types.isNotEmpty) 'types': types.join(','),
        'limit': limit.clamp(1, 100),
      },
    );
    return GlobalSearchResult.fromJson(data);
  }

  /// [retryable] 只给幂等请求 (GET、建成员等): 连接被掐时按退避
  /// 自动重试, 3 次都失败才把错误抛给界面。非幂等写请求结果未知
  /// 时不自动重试, 避免重复执行; 有状态码的明确拒绝
  /// (badResponse) 永不重试。
  ///
  /// [retryReceiveTimeout] 默认 true 只给幂等写/下载: 接收超时
  /// 意味着服务端可能仍在算, JSON GET 再重试只会把同一慢查询
  /// 叠三份打回 Hub 池 (2026-12-20 群聊 timeline 6-36s, 重试
  /// 放大成全屏超时), 故 get/getList 关掉; 连接类错误 (链路被
  /// 掐, 服务端没在算) 照常重试自愈。
  Future<Response<dynamic>> _request(
    Future<Response<dynamic>> Function() action, {
    bool retryable = false,
    bool retryReceiveTimeout = true,
  }) async {
    int attempt = 0;
    while (true) {
      try {
        return await action();
      } on DioException catch (error) {
        final bool transient = error.response == null &&
            (error.type == DioExceptionType.connectionTimeout ||
                error.type == DioExceptionType.sendTimeout ||
                (retryReceiveTimeout &&
                    error.type == DioExceptionType.receiveTimeout) ||
                error.type == DioExceptionType.connectionError ||
                error.type == DioExceptionType.unknown);
        final bool rateLimited =
            retryable && error.response?.statusCode == 429;
        if ((!retryable || !transient) && !rateLimited ||
            attempt >= _retryDelays.length) {
          throw _mapError(error);
        }
        if (rateLimited) {
          // M5: honor Retry-After + jitter, capped at 30s.
          final int secs = int.tryParse(
                  error.response?.headers.value('Retry-After') ?? '') ??
              1;
          final int capped = math.min(secs, 30);
          await Future<void>.delayed(Duration(
              seconds: capped,
              milliseconds: math.Random().nextInt(500)));
        } else {
          await Future<void>.delayed(_retryDelays[attempt]);
        }
        attempt++;
      }
    }
  }

  ApiException _mapError(DioException error) {
    final String? traceId = error.response?.headers.value('X-Trace-Id');
    switch (error.type) {
      case DioExceptionType.connectionTimeout:
      case DioExceptionType.sendTimeout:
      case DioExceptionType.receiveTimeout:
      case DioExceptionType.transformTimeout:
        return ApiException.timeout(traceId: traceId);
      case DioExceptionType.connectionError:
        return ApiException.network(traceId: traceId);
      case DioExceptionType.badCertificate:
        return ApiException.network(
          message: tr('证书校验失败, 请检查 Hub 地址'),
          traceId: traceId,
        );
      case DioExceptionType.cancel:
        return ApiException.network(message: tr('请求已取消'), traceId: traceId);
      case DioExceptionType.badResponse:
        final int statusCode = error.response?.statusCode ?? 0;
        // 下载类请求 responseType=bytes, 错误体也是字节: 先解码再读
        // detail, 不然 Hub 的中文超限/不存在提示会被默认文案盖掉。
        dynamic rawBody = error.response?.data;
        if (rawBody is List<int>) {
          try {
            rawBody = jsonDecode(utf8.decode(rawBody));
          } catch (_swE, _swSt) { logSwallowed('api_client.dart', _swE, _swSt);
            rawBody = null;
          }
        } else if (rawBody is String && rawBody.trim().startsWith('{')) {
          try {
            rawBody = jsonDecode(rawBody);
          } catch (_swE, _swSt) { logSwallowed('api_client.dart', _swE, _swSt);
            // 保留字符串, _readBackendMessage 读不到就走默认文案。
          }
        }
        final Map<String, dynamic> body = asJsonMap(rawBody);
        final String? backendMessage = _readBackendMessage(body);
        final String? code = readString(body, 'code');
        Duration? retryAfter;
        if (statusCode == 429) {
          final String? retryAfterHeader =
              error.response?.headers.value('Retry-After');
          final int? seconds = int.tryParse(retryAfterHeader ?? '');
          if (seconds != null) {
            retryAfter = Duration(seconds: seconds);
          }
        }
        return ApiException.fromStatusCode(
          statusCode: statusCode,
          code: code,
          backendMessage: backendMessage,
          traceId: traceId,
          retryAfter: retryAfter,
        );
      case DioExceptionType.unknown:
        return ApiException.network(
          message: error.message,
          traceId: traceId,
        );
    }
  }
}


/// 路径段编码: ID 含 / 等字符时不拼错路径。
String _enc(String value) => Uri.encodeComponent(value);

/// 后端错误文案: FastAPI 返回 detail (字符串 / [{msg}] / {msg}),
/// 只读 message 会把具体原因丢掉。
String? _readBackendMessage(Map<String, dynamic> body) {
  final dynamic detail = body['detail'];
  if (detail is String && detail.trim().isNotEmpty) {
    return detail;
  }
  if (detail is List && detail.isNotEmpty) {
    final List<String> msgs = <String>[];
    for (final dynamic item in detail) {
      if (item is Map) {
        final dynamic msg = item['msg'];
        if (msg != null) msgs.add(_zhFieldError(item['loc'], msg.toString()));
      } else if (item != null) {
        msgs.add(item.toString());
      }
    }
    if (msgs.isNotEmpty) return msgs.join('; ');
  }
  if (detail is Map) {
    final dynamic msg = detail['msg'];
    if (msg != null) return msg.toString();
  }
  final String? message = readString(body, 'message');
  if (message != null && message.isNotEmpty) return message;
  final String? error = readString(body, 'error');
  if (error != null && error.isNotEmpty) return error;
  return null;
}

/// FastAPI 422 的一条校验错误翻成中文并指明字段:
/// loc 形如 ["body", "endpoint"], msg 是英文原文。只翻常见句式,
/// 其余保留原文但带上字段名, 不让用户对着一句英文猜哪个字段错了。
String _zhFieldError(dynamic loc, String msg) {
  String? field;
  if (loc is List && loc.isNotEmpty) {
    final dynamic last = loc.last;
    if (last is String && last != 'body') field = last;
  }
  final Map<String, String> labels = <String, String>{
    'agent_id': 'agent_id',
    'name': tr('成员名称'),
    'endpoint': tr('连接地址'),
    'capabilities': tr('能力'),
    'title': tr('标题'),
    'body': tr('内容'),
  };
  final String label = field == null ? '' : (labels[field] ?? field);
  final String zh = switch (msg) {
    'String should have at least 1 character' => tr('不能为空'),
    'Field required' => tr('必填, 不能空着'),
    _ => msg,
  };
  return label.isEmpty ? zh : '$label: $zh';
}

/// 账本/审计行严格解析 (B-1): 非 List 或含非 Map 条目是错载,
/// 抛错让 UI 显加载失败, 不静默变空列表/空行编造暂无。
List<Map<String, dynamic>> parseLedgerRows(dynamic raw) {
  if (raw is! List || raw.any((dynamic item) => item is! Map)) {
    throw ApiException(
      statusCode: null,
      message: tr('Hub 返回的数据格式错误, 请稍后重试'),
    );
  }
  return raw.map((dynamic item) => asJsonMap(item)).toList();
}

/// 将任意响应体防御式解析为 Map, 不符合预期时返回空 Map。
Map<String, dynamic> asJsonMap(dynamic data) {
  if (data is Map<String, dynamic>) {
    return data;
  }
  if (data is Map) {
    return data.map(
      (dynamic key, dynamic value) =>
          MapEntry<String, dynamic>(key.toString(), value),
    );
  }
  return <String, dynamic>{};
}

/// 将任意响应体防御式解析为 List, 不符合预期时返回空 List。
List<dynamic> asJsonList(dynamic data) {
  if (data is List) {
    return data;
  }
  if (data is Map && data['items'] is List) {
    return data['items'] as List<dynamic>;
  }
  return <dynamic>[];
}

/// 列表元素必须是 JSON 对象, 否则按数据格式错误抛 ApiException (不抛 TypeError)。
Map<String, dynamic> _asListItem(dynamic item) {
  if (item is Map<String, dynamic>) return item;
  if (item is Map) {
    return item.map((dynamic k, dynamic v) => MapEntry<String, dynamic>(k.toString(), v));
  }
  throw ApiException(
    statusCode: null,
    code: 'bad_format',
    message: tr('Hub 返回的数据格式错误, 请稍后重试'),
  );
}

/// 从 Map 中安全读取字符串字段。
String? readString(Map<String, dynamic> map, String key) {
  final dynamic value = map[key];
  if (value is String) {
    return value;
  }
  return null;
}

/// 从 Map 中安全读取整数字段。
int? readInt(Map<String, dynamic> map, String key) {
  final dynamic value = map[key];
  if (value is int) {
    return value;
  }
  if (value is num) {
    return value.toInt();
  }
  if (value is String) {
    return int.tryParse(value);
  }
  return null;
}

/// 从 Map 中安全读取浮点数字段。
double? readDouble(Map<String, dynamic> map, String key) {
  final dynamic value = map[key];
  if (value is num) {
    return value.toDouble();
  }
  if (value is String) {
    return double.tryParse(value);
  }
  return null;
}

/// 从 Map 中安全读取布尔字段。
bool? readBool(Map<String, dynamic> map, String key) {
  final dynamic value = map[key];
  if (value is bool) {
    return value;
  }
  return null;
}
