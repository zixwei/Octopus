/// 全局静态配置: Hub 地址、轮询间隔、超时时间。
class AppConfig {
  AppConfig._();

  /// Hub 默认地址。
  static const String defaultHubUrl = 'http://127.0.0.1:8000';

  /// SSE 断开超过该时长仍未恢复, 才启用轮询回退 (回退只是兜底,
  /// 正常情况页面只靠 SSE 事件刷新, 不轮询)。
  static const Duration eventStreamFallbackAfter = Duration(seconds: 30);

  /// 连接超时。远程模式经 Tailscale Funnel 跨境建连 (TLS+中继),
  /// 5 秒不够, 真机给 guse 建成员时误报超时 (2026-12-15)。
  static const Duration connectTimeout = Duration(seconds: 20);

  /// 响应(接收)超时。远程 Hub 同上, 放宽到 30 秒。
  static const Duration receiveTimeout = Duration(seconds: 30);
}
