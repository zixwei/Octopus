/// 统一的 API 异常类型。
class ApiException implements Exception {
  const ApiException({
    required this.statusCode,
    required this.message,
    this.code,
    this.traceId,
    this.retryAfter,
  });

  /// HTTP 状态码, 超时/网络错误等无状态码场景为 null。
  final int? statusCode;

  /// 后端返回的业务错误码。
  final String? code;

  /// 面向用户的中文提示文案。
  final String message;

  /// 用于排查问题的链路追踪 ID。
  final String? traceId;

  /// 429 时后端建议的重试等待时间。
  final Duration? retryAfter;

  /// 根据 HTTP 状态码生成默认中文文案, 可被后端返回的 message 覆盖。
  factory ApiException.fromStatusCode({
    required int statusCode,
    String? code,
    String? backendMessage,
    String? traceId,
    Duration? retryAfter,
  }) {
    // Hub 的 detail 常是裸英文错误码 (如 subscription_missing),
    // 直接展示用户看不懂还以为没反应; 已知码翻成人话 + 下一步。
    final String? friendly = friendlyErrorMessage(backendMessage ?? code);
    final String message = friendly ??
        (backendMessage?.trim().isNotEmpty == true
            ? backendMessage!
            : _defaultMessageFor(statusCode, retryAfter));
    return ApiException(
      statusCode: statusCode,
      code: code,
      message: message,
      traceId: traceId,
      retryAfter: retryAfter,
    );
  }

  /// 连接/响应超时, 结果未知。
  factory ApiException.timeout({String? traceId}) {
    return ApiException(
      statusCode: null,
      code: 'timeout',
      message: '请求超时, 结果未知。网络慢时再点一次即可, 已建好的不会重复建',
      traceId: traceId,
    );
  }

  /// 网络不可用等非 HTTP 错误。
  factory ApiException.network({String? message, String? traceId}) {
    return ApiException(
      statusCode: null,
      code: 'network_error',
      message: message ?? '网络连接失败, 请检查 Hub 地址或网络',
      traceId: traceId,
    );
  }

  static String _defaultMessageFor(int statusCode, Duration? retryAfter) {
    switch (statusCode) {
      case 401:
        return '密钥无效, 请重新填写租户密钥';
      case 403:
        return '无权限访问该资源, 或配额已超限';
      case 404:
        return '资源不存在, 或不属于当前租户';
      case 409:
        return '数据已发生冲突, 请刷新后重试';
      case 422:
        return '请求参数不合法';
      case 429:
        final int seconds = retryAfter?.inSeconds ?? 0;
        return seconds > 0
            ? '请求过于频繁, 请在 $seconds 秒后重试'
            : '请求过于频繁, 请稍后重试';
      default:
        if (statusCode >= 500) {
          return 'Hub 服务异常, 请稍后重试';
        }
        return '请求失败, 请稍后重试';
    }
  }

  @override
  String toString() => 'ApiException(statusCode: $statusCode, code: $code, '
      'message: $message, traceId: $traceId, retryAfter: $retryAfter)';
}

/// Hub 裸错误码 -> 中文人话 (含下一步)。未知码返回 null, 走原文。
String? friendlyErrorMessage(String? raw) {
  switch (raw?.trim()) {
    case 'subscription_missing':
      return '这个成员还没有绑定订阅, 不能直接批准。云上的 agent 不用批准: '
          '在设置里打开远程连接、生成连接码发给它, 它凭连接码连进来就会自动接入。';
    case 'subscription_expired':
      return '这个成员的订阅已过期, 续费或重新绑定后再批准。';
    case 'subscription_bound':
      return '这份订阅已经绑给别的成员了, 一个订阅只能绑一个成员。';
    case 'admission_not_confirmed':
      return '还差主人确认这一步, 确认后再批准接入。';
    case 'card_not_verified':
      return '这个成员的身份还没核验通过, 核验后再批准接入。';
    case 'agent_id_taken':
      return '这个名字已被占用, 换个名字再连接。';
    case 'reserved_agent_id':
      return '这个名字是系统预留的, 换个名字再连接。';
    case 'invalid_agent_id':
      return '成员名字不合法, 换个名字再连接。';
    case 'invalid_connect_code':
      return '连接码无效或已过期, 重新生成一个再发给 agent。';
    case 'invalid_secret_name':
      return '密钥名字不合法: 用字母或数字开头, 只用字母、数字、点、下划线、连字符。';
    case 'invalid_secret_value':
      return '密钥内容不能为空。';
    case 'secret_value_too_large':
      return '密钥内容太长了, 超过上限。';
    case 'unknown_agent':
      return '授权名单里有还没接入的成员, 先让它接入再授权。';
    case 'secret_not_found':
      return '这条密钥已经不在了, 刷新列表再看。';
    case 'secret_vault_unavailable':
    case 'secret_decrypt_failed':
      return '密钥库暂时打不开, 不是你操作错了。重启 Octopus 后再试。';
    default:
      return null;
  }
}
