/// 全局静态配置: Hub 地址、轮询间隔、超时时间。
class AppConfig {
  AppConfig._();

  /// Hub 默认地址。
  static const String defaultHubUrl = 'http://127.0.0.1:8000';

  /// 任务详情页轮询间隔。
  static const Duration taskDetailPollInterval = Duration(seconds: 2);

  /// 批准列表轮询间隔。
  static const Duration approvalPollInterval = Duration(seconds: 5);

  /// 通用列表页轮询间隔。
  static const Duration listPollInterval = Duration(seconds: 10);

  /// 连接超时。
  static const Duration connectTimeout = Duration(seconds: 5);

  /// 响应(接收)超时。
  static const Duration receiveTimeout = Duration(seconds: 15);
}
