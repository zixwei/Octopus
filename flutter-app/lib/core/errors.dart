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
    final String message = backendMessage?.trim().isNotEmpty == true
        ? backendMessage!
        : _defaultMessageFor(statusCode, retryAfter);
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
      message: '请求超时, 结果未知, 请稍后检查任务状态',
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
