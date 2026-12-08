import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'auth_store.dart';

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
            } catch (_) {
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
  })  : _authStore = authStore,
        _httpClient = httpClient ?? HttpClient(),
        _ownsHttpClient = httpClient == null,
        _streamOpener = streamOpener;

  final AuthStore _authStore;
  final HttpClient _httpClient;
  final bool _ownsHttpClient;

  /// 测试注入的 opener; 为空时用实例的 HttpClient 直连。
  final StreamOpener? _streamOpener;

  /// 重连退避起点, 每次翻倍。
  final Duration reconnectBase;

  /// 重连退避上限。
  final Duration reconnectMax;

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
  List<String>? _tasks;
  bool _disposed = false;
  int _generation = 0;
  // 当前流的订阅: 字节流经 utf8 解码后是 String 流。
  StreamSubscription<String>? _subscription;

  /// 当前流的结束信号: dispose 时主动完成, 避免 _runLoop 悬在
  /// await done.future 上 (取消订阅不会触发 onDone)。
  Completer<void>? _streamDone;

  /// 默认 opener: 一个 HttpClient 管整条连接生命周期, 重连复用同一 client。
  Future<Stream<List<int>>> _instanceOpener(
    Uri uri,
    Map<String, String> headers,
  ) async {
    final HttpClientRequest request = await _httpClient.getUrl(uri);
    headers.forEach(request.headers.set);
    final HttpClientResponse response = await request.close();
    if (response.statusCode != HttpStatus.ok) {
      await response.drain();
      throw EventStreamHttpException(response.statusCode);
    }
    return response;
  }

  /// 开始连接 (可重复调用: 换 tasks 过滤会重建连接)。
  void connect({List<String>? tasks}) {
    _tasks = tasks;
    _lastError = null;
    _generation++;
    _runLoop(_generation);
  }

  /// 彻底关闭: 停掉重连循环、关掉当前流、关闭控制器。
  Future<void> dispose() async {
    _disposed = true;
    _generation++;
    await _subscription?.cancel();
    _subscription = null;
    if (_streamDone != null && !_streamDone!.isCompleted) {
      _streamDone!.complete();
    }
    _streamDone = null;
    if (_ownsHttpClient) {
      _httpClient.close(force: true);
    }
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
          _lastError = '缺少租户密钥';
          _setStatus(EventStreamStatus.disconnected);
          return;
        }
        final StreamOpener opener = _streamOpener ?? _instanceOpener;
        final Stream<List<int>> byteStream =
            await opener(_buildUri(hubUrl), <String, String>{
          'X-API-Key': tenantKey,
          'Accept': 'text/event-stream',
          'Cache-Control': 'no-cache',
        });
        if (_disposed || generation != _generation) {
          return;
        }
        backoff = reconnectBase;
        _lastError = null;
        _setStatus(EventStreamStatus.connected);
        final SseParser parser = SseParser();
        final Completer<void> done = Completer<void>();
        _streamDone = done;
        _subscription = byteStream.transform(utf8.decoder).listen(
          (String chunk) {
            for (final HubEvent event in parser.add(chunk)) {
              if (event.seq != null) {
                _lastSeq = event.seq;
              } else if (event.type == 'resync') {
                // resync 帧没有 id: data.latest_seq 即全量刷新后的游标。
                final dynamic latest = event.data['latest_seq'];
                if (latest is int) {
                  _lastSeq = latest;
                }
              }
              if (!_eventsController.isClosed) {
                _eventsController.add(event);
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
        await _subscription?.cancel();
        _subscription = null;
        _streamDone = null;
        if (_disposed || generation != _generation) {
          return;
        }
        // 流正常结束 (服务端断开慢消费者、网络中断): 退避后重连,
        // since 已记到 _lastSeq, 重连自动补齐。
        _setStatus(EventStreamStatus.disconnected);
      } on EventStreamHttpException catch (error) {
        // 400/401/403: 密钥不对或任务过滤非法, 重连也没用, 停连;
        // 页面靠轮询回退继续工作, 不在这里死循环刷 Hub。
        _lastError = 'Hub 拒绝 SSE 连接 (${error.statusCode})';
        _setStatus(EventStreamStatus.disconnected);
        return;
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
