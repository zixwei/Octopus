import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'auth_store.dart';
import 'l10n.dart';
import 'app_log.dart';

/// Hub 实时推送 (SSE) 客户端, #yrqyzz part 2。
///
/// 服务端: GET /events/stream (text/event-stream, 只认租户密钥 X-API-Key)。
/// 帧格式: `id: <tenant_seq>` + `event: <outbox 类型>` + `data: <envelope JSON>`,
/// 空闲每 25s 一条 `: ping` 注释心跳; 断线续传用 `?since=<seq>`,
/// 游标超出 7 天保留窗口时服务端发 `resync` 事件, 客户端应全量刷新。
/// 慢消费者会被服务端断开 (队列上限 100), 客户端用 since 重连补齐。
///
/// 不用 EventSource: Dart 没有内置 EventSource, 且它不能自定义请求头;
/// 直接用 dart:io HttpClient 做流式读。
class HubEvent {
  const HubEvent({required this.type, required this.data, this.seq});

  /// outbox 事件类型, 如 task.message / task.status.changed /
  /// artifact.completed / approval.requested / resync。
  final String type;

  /// envelope JSON, 与对应 REST 接口返回的字段一致 (含 task_id)。
  final Map<String, dynamic> data;

  /// 租户内递增序号 (tenant_seq), resync 帧没有 id, 为 null。
  final int? seq;
}

enum EventStreamStatus {
  connecting,
  connected,
  disconnected,
}

/// 纯 SSE 帧解析器, 不碰网络, 可直接单测。
///
/// 按 SSE 语义: 空行派发一帧; `: ` 开头是注释 (心跳) 直接忽略;
/// 多个 `data:` 行用换行拼接; 无 event 行的帧按 `message` 计。
class SseParser {
  String _buffer = '';
  String? _id;
  String? _event;
  final StringBuffer _data = StringBuffer();

  /// 喂入一段文本 (已按 UTF-8 解码), 返回本段内解析完成的事件。
  List<HubEvent> add(String chunk) {
    final List<HubEvent> out = <HubEvent>[];
    _buffer += chunk;
    int index;
    while ((index = _buffer.indexOf('\n')) != -1) {
      String line = _buffer.substring(0, index);
      _buffer = _buffer.substring(index + 1);
      if (line.endsWith('\r')) {
        line = line.substring(0, line.length - 1);
      }
      if (line.isEmpty) {
        if (_event != null || _data.isNotEmpty) {
          final String type = _event ?? 'message';
          Map<String, dynamic> data = <String, dynamic>{};
          final String raw = _data.toString();
          if (raw.isNotEmpty) {
            try {
              final dynamic decoded = jsonDecode(raw);
              if (decoded is Map<String, dynamic>) {
                data = decoded;
              }
            } catch (_swE, _swSt) { logSwallowed('event_stream.dart', _swE, _swSt);
              // data 不是合法 JSON: 丢弃该帧数据, 事件本身仍派发,
              // 页面收到后按 REST 全量刷新, 不会因此丢更新。
              data = <String, dynamic>{};
            }
          }
          out.add(HubEvent(
            type: type,
            data: data,
            seq: int.tryParse(_id ?? ''),
          ));
        }
        _id = null;
        _event = null;
        _data.clear();
        continue;
      }
      if (line.startsWith(':')) {
        continue; // 注释行: 心跳, 忽略。
      }
      final int colon = line.indexOf(':');
      final String field = colon == -1 ? line : line.substring(0, colon);
      String value = colon == -1 ? '' : line.substring(colon + 1);
      if (value.startsWith(' ')) {
        value = value.substring(1);
      }
      switch (field) {
        case 'id':
          _id = value;
        case 'event':
          _event = value;
        case 'data':
          if (_data.isNotEmpty) {
            _data.write('\n');
          }
          _data.write(value);
      }
    }
    return out;
  }
}

/// 打开一条 SSE 流并返回字节流。默认走 HttpClient, 测试可注入假实现。
typedef StreamOpener = Future<Stream<List<int>>> Function(
  Uri uri,
  Map<String, String> headers,
);

/// SSE 连接失败 (HTTP 非 200), 携带状态码, 供重连策略区分处理。
class EventStreamHttpException implements Exception {
  EventStreamHttpException(this.statusCode);

  final int statusCode;

  /// PR #51 P2-3: 5xx 与 408/429 是服务端/临时错误, 应退避重试;
  /// 其余 4xx (密钥不对、任务过滤非法) 才是终态。
  bool get isRetryable =>
      statusCode >= 500 || statusCode == 408 || statusCode == 429;

  @override
  String toString() => 'EventStreamHttpException($statusCode)';
}

/// 一条常驻 SSE 连接: 自动重连 (since 断线续传), 4xx 视为致命错误停连。
///
/// 页面用法: connect() 后订阅 [events] 刷新页面, 订阅 [status] 在断开
/// 超过阈值时启用轮询回退、恢复后停掉回退。不要用轮询代替本类。
class EventStream {
  EventStream({
    required AuthStore authStore,
    HttpClient? httpClient,
    StreamOpener? streamOpener,
    this.reconnectBase = const Duration(seconds: 1),
    this.reconnectMax = const Duration(seconds: 30),
    this.idleTimeout = const Duration(seconds: 60),
    this.cursorPersistThrottle = const Duration(seconds: 2),
  })  : _authStore = authStore,
        _httpClient = httpClient,
        _streamOpener = streamOpener;

  final AuthStore _authStore;

  /// 外部注入的 client (测试用): 不归我们关, 建流失败/超时后仍按旧行为,
  /// 悬空的尝试无法从外部关。为空时每次建流新建一个 client (见 _attemptClient)。
  final HttpClient? _httpClient;

  /// 本次建流尝试独占的 client (自有 client 时每尝试一个): 超时、失败
  /// 或流结束时关掉, 让卡住的 getUrl / 等响应头真正结束。
  /// Future.timeout 只丢弃 Future, 不取消原操作 (PR #66 复审)。
  HttpClient? _attemptClient;

  /// 测试注入的 opener; 为空时用 _instanceOpener 直连。
  final StreamOpener? _streamOpener;

  /// 重连退避起点, 每次翻倍。
  final Duration reconnectBase;

  /// 重连退避上限。
  final Duration reconnectMax;

  /// PR #51 P2-5: 读看门狗。Hub 空闲每 25s 发 `: ping`; 超过该时长一个
  /// 字节都没收到 (网络/代理静默停发但不关连接) 就判定断开并重连。
  /// Duration.zero 关闭看门狗。
  final Duration idleTimeout;

  /// F4: 游标持久化的节流间隔。事件密时不每条都写安全存储,
  /// 合并成至多每间隔写一次最新值; 流结束 / dispose 时立即 flush,
  /// 节流丢的尾巴至多让下次 since 偏旧 (回放重复, 不丢事件)。
  final Duration cursorPersistThrottle;

  /// 最近一次收到字节 (事件或心跳) 的时间, 供诊断。
  DateTime? get lastDataAt => _lastDataAt;
  DateTime? _lastDataAt;

  final StreamController<HubEvent> _eventsController =
      StreamController<HubEvent>.broadcast();
  final StreamController<EventStreamStatus> _statusController =
      StreamController<EventStreamStatus>.broadcast();

  Stream<HubEvent> get events => _eventsController.stream;
  Stream<EventStreamStatus> get status => _statusController.stream;
  EventStreamStatus get currentStatus => _status;
  int? get lastSeq => _lastSeq;
  String? get lastError => _lastError;

  EventStreamStatus _status = EventStreamStatus.disconnected;
  int? _lastSeq;
  String? _lastError;

  /// F4 持久化游标状态: 只对无 tasks 过滤的全租户流启用 (主壳那条)。
  /// 带过滤的页面流 (如任务详情 since=0 回放) 不读不写, 免得回放的
  /// 旧 seq 把全租户游标写退、或多条页面流互相覆盖。
  String? _cursorKey;
  int? _persistedSeq;
  Timer? _cursorPersistTimer;
  bool _explicitSince = false;

  bool get _cursorPersistenceEnabled =>
      _tasks == null || _tasks!.isEmpty;

  /// 事件推进游标后调用: 只进不退地记待写值, 节流落盘。
  /// 先派发事件再记游标 (调用处顺序), 崩在中间至多重复回放。
  void _noteSeqForPersistence(int seq) {
    if (!_cursorPersistenceEnabled || _cursorKey == null) return;
    if (_persistedSeq != null && seq <= _persistedSeq!) return;
    if (_cursorPersistTimer?.isActive ?? false) return;
    _cursorPersistTimer = Timer(cursorPersistThrottle, () {
      unawaited(_flushCursor());
    });
  }

  Future<void> _flushCursor() async {
    _cursorPersistTimer?.cancel();
    _cursorPersistTimer = null;
    final String? key = _cursorKey;
    final int? seq = _lastSeq;
    if (!_cursorPersistenceEnabled || key == null || seq == null) return;
    if (_persistedSeq != null && seq <= _persistedSeq!) return;
    _persistedSeq = seq;
    await _authStore.writeEventCursor(key, seq);
  }
  List<String>? _tasks;
  bool _disposed = false;
  int _generation = 0;
  // 当前流的订阅: 字节流经 utf8 解码后是 String 流。
  StreamSubscription<String>? _subscription;

  /// 当前流的结束信号: dispose 时主动完成, 避免 _runLoop 悬在
  /// await done.future 上 (取消订阅不会触发 onDone)。
  Completer<void>? _streamDone;

  /// 关掉一次建流尝试独占的 client (自有 client 时才有; 注入 opener
  /// 或注入 client 时传 null, 什么都不做)。HttpClient.close 是幂等的。
  void _closeAttemptClient(HttpClient? client) {
    if (client == null) return;
    if (identical(_attemptClient, client)) {
      _attemptClient = null;
    }
    client.close(force: true);
  }

  /// 默认 opener: 每次建流用一个新 client (自有 client 时), 失败或
  /// 超时后由 _runLoop 关掉本次尝试 (见 _closeAttemptClient); 外部
  /// 注入的 client 不归我们关, 沿用。
  Future<Stream<List<int>>> _instanceOpener(
    Uri uri,
    Map<String, String> headers,
  ) async {
    final HttpClient client = _httpClient ?? HttpClient();
    if (_httpClient == null) {
      _attemptClient = client;
    }
    final HttpClientRequest request = await client.getUrl(uri);
    headers.forEach(request.headers.set);
    final HttpClientResponse response = await request.close();
    if (response.statusCode != HttpStatus.ok) {
      await response.drain();
      throw EventStreamHttpException(response.statusCode);
    }
    return response;
  }

  /// 开始连接 (可重复调用: 换 tasks 过滤会重建连接)。
  ///
  /// [since]: 初始续传游标 (PR #51 P2-4)。页面先取 REST 快照、后建流时,
  /// 传 0 让 Hub 从头回放本过滤范围内的事件 (超 500 条会发 resync),
  /// 快照与订阅生效之间发生的变化不会丢; 只应配合 tasks 过滤使用,
  /// 不带过滤的全租户流不要传 (会回放整个租户)。
  void connect({List<String>? tasks, int? since}) {
    _tasks = tasks;
    if (since != null) {
      _lastSeq = since;
      // 调用方给了明确游标: 不再让持久化游标覆盖它。
      _explicitSince = true;
    }
    _lastError = null;
    _generation++;
    _runLoop(_generation);
  }

  /// 彻底关闭: 停掉重连循环、关掉当前流、关闭控制器。
  Future<void> dispose() async {
    // F4: 关流前把节流中的游标尾巴落盘, 升级重启后带 since 回放。
    await _flushCursor();
    _disposed = true;
    _generation++;
    await _subscription?.cancel();
    _subscription = null;
    if (_streamDone != null && !_streamDone!.isCompleted) {
      _streamDone!.complete();
    }
    _streamDone = null;
    // 可能还在建流的尝试: 关掉它独占的 client, 让卡住的 getUrl /
    // 等响应头真正结束; 注入的 client 不归我们关, 这里不动它。
    _closeAttemptClient(_attemptClient);
    await _eventsController.close();
    await _statusController.close();
  }

  void _setStatus(EventStreamStatus status) {
    if (_disposed || _statusController.isClosed) {
      return;
    }
    _status = status;
    _statusController.add(status);
  }

  Uri _buildUri(String hubUrl) {
    final Uri base = Uri.parse(hubUrl);
    final Map<String, String> query = <String, String>{};
    if (_lastSeq != null) {
      query['since'] = _lastSeq.toString();
    }
    if (_tasks != null && _tasks!.isNotEmpty) {
      query['tasks'] = _tasks!.join(',');
    }
    return base.replace(
      path: '${base.path.replaceAll(RegExp(r'/+$'), '')}/events/stream',
      queryParameters: query.isEmpty ? null : query,
    );
  }

  Future<void> _runLoop(int generation) async {
    Duration backoff = reconnectBase;
    _setStatus(EventStreamStatus.connecting);
    while (!_disposed && generation == _generation) {
      try {
        // Hub 地址每次重连前现读, 用户在设置页改了地址也能跟上。
        // 读凭据失败 (如安全存储不可用) 也按断线处理、退避重试,
        // 不把异常抛回调用方 (页面 initState 里建流, 抛错会炸掉整页)。
        final String hubUrl = await _authStore.readHubUrl();
        final String? tenantKey = await _authStore.readTenantKey();
        if (_disposed || generation != _generation) {
          return;
        }
        if (tenantKey == null || tenantKey.isEmpty) {
          _lastError = tr('缺少租户密钥');
          _setStatus(EventStreamStatus.disconnected);
          return;
        }
        // F4: 全租户流首连 (含升级重启后) 从持久化游标续传, 不再
        // 裸连丢掉停机期间的事件。键含 hub+租户哈希: 身份变了就换
        // 键重读, 旧身份的内存游标不带进新身份 (防串)。游标已过期
        // 被服务端修剪时服务端发 resync, 页面全量刷新 (既有协议)。
        if (_cursorPersistenceEnabled) {
          String? tenantId;
          try {
            // 同 readEventCursor: 安全存储挂住不能拖死首连, 超时
            // 回退用租户密钥哈希做身份。
            tenantId = await _authStore
                .readTenantId()
                .timeout(const Duration(seconds: 3));
          } catch (_swE, _swSt) { logSwallowed('event_stream.dart', _swE, _swSt);
            tenantId = null; // 读不到租户 ID 就用租户密钥哈希做身份。
          }
          if (_disposed || generation != _generation) {
            return;
          }
          final String key = AuthStore.eventCursorStorageKey(
            hubUrl: hubUrl,
            tenantIdentity:
                (tenantId != null && tenantId.isNotEmpty) ? tenantId : tenantKey,
          );
          if (key != _cursorKey) {
            await _flushCursor();
            _cursorKey = key;
            _persistedSeq = await _authStore.readEventCursor(key);
            if (!_explicitSince) {
              _lastSeq = _persistedSeq;
            }
          }
        }
        final StreamOpener opener = _streamOpener ?? _instanceOpener;
        Future<Stream<List<int>>> opening =
            opener(_buildUri(hubUrl), <String, String>{
          'X-API-Key': tenantKey,
          'Accept': 'text/event-stream',
          'Cache-Control': 'no-cache',
        });
        // 本次尝试独占的 client (注入 opener 时为 null): 超时、失败或
        // 流结束时关掉, 见 _closeAttemptClient。
        final HttpClient? attemptClient = _attemptClient;
        if (idleTimeout > Duration.zero) {
          // 等响应头也受看门狗约束: 超时抛 TimeoutException, 走断线重连。
          opening = opening.timeout(idleTimeout);
        }
        final Stream<List<int>> byteStream;
        try {
          byteStream = await opening;
        } catch (_swE, _swSt) { logSwallowed('event_stream.dart', _swE, _swSt);
          // 建流失败 (含超时): Future.timeout 不取消原操作, 迟到的
          // 尝试没人接了; 关掉它独占的 client, 让卡住的 getUrl /
          // 等响应头真正结束, 不留悬空连接 (PR #66 复审)。
          _closeAttemptClient(attemptClient);
          rethrow;
        }
        if (_disposed || generation != _generation) {
          _closeAttemptClient(attemptClient);
          return;
        }
        backoff = reconnectBase;
        _lastError = null;
        _setStatus(EventStreamStatus.connected);
        final SseParser parser = SseParser();
        final Completer<void> done = Completer<void>();
        _streamDone = done;
        Timer? watchdog;
        bool stalled = false;
        void armWatchdog() {
          watchdog?.cancel();
          if (idleTimeout <= Duration.zero) return;
          watchdog = Timer(idleTimeout, () {
            stalled = true;
            if (!done.isCompleted) {
              done.complete();
            }
          });
        }

        _lastDataAt = DateTime.now();
        armWatchdog();
        _subscription = byteStream.transform(utf8.decoder).listen(
          (String chunk) {
            // 任何字节 (事件或 `: ping` 心跳) 都说明连接活着。
            _lastDataAt = DateTime.now();
            armWatchdog();
            for (final HubEvent event in parser.add(chunk)) {
              int? advancedTo;
              if (event.seq != null) {
                _lastSeq = event.seq;
                advancedTo = event.seq;
              } else if (event.type == 'resync') {
                // resync 帧没有 id: data.latest_seq 即全量刷新后的游标。
                final dynamic latest = event.data['latest_seq'];
                if (latest is int) {
                  _lastSeq = latest;
                  advancedTo = latest;
                }
              }
              if (!_eventsController.isClosed) {
                _eventsController.add(event);
              }
              // F4: 派发后再记持久化游标 (节流落盘); 崩在派发与
              // 落盘之间至多下次重复回放, 不会跳过未处理事件。
              if (advancedTo != null) {
                _noteSeqForPersistence(advancedTo);
              }
            }
          },
          onError: (_) {
            if (!done.isCompleted) {
              done.complete();
            }
          },
          onDone: () {
            if (!done.isCompleted) {
              done.complete();
            }
          },
          cancelOnError: true,
        );
        await done.future;
        watchdog?.cancel();
        await _subscription?.cancel();
        _subscription = null;
        _streamDone = null;
        _closeAttemptClient(attemptClient);
        if (_disposed || generation != _generation) {
          return;
        }
        if (stalled) {
          _lastError = tr('SSE 心跳超时');
        }
        // 流正常结束 (服务端断开慢消费者、网络中断): 退避后重连,
        // since 已记到 _lastSeq, 重连自动补齐。
        _setStatus(EventStreamStatus.disconnected);
        // F4: 断流即 flush 节流中的游标, 进程随后被升级重启也不丢尾。
        unawaited(_flushCursor());
      } on EventStreamHttpException catch (error) {
        _lastError = trf('Hub 拒绝 SSE 连接 ({0})', <Object?>[error.statusCode]);
        _setStatus(EventStreamStatus.disconnected);
        if (!error.isRetryable) {
          // 400/401/403/404: 密钥不对或任务过滤非法, 重连也没用, 停连;
          // 页面靠轮询回退继续工作, 不在这里死循环刷 Hub。
          return;
        }
        // PR #51 P2-3: 5xx/408/429 落到下面的退避重连。
      } catch (error) {
        _lastError = error.toString();
        _setStatus(EventStreamStatus.disconnected);
      }
      if (_disposed || generation != _generation) {
        return;
      }
      await Future<void>.delayed(backoff);
      backoff = Duration(
        milliseconds:
            (backoff.inMilliseconds * 2).clamp(0, reconnectMax.inMilliseconds),
      );
      if (!_disposed && generation == _generation) {
        _setStatus(EventStreamStatus.connecting);
      }
    }
  }
}
