import 'dart:convert';
import 'dart:ui';

/// 默认窗口 16:9 (主流笔记本/显示器比例), 1280x720 起步。
const Size kDefaultWindowSize = Size(1280, 720);

/// 最小窗口同为 16:9, 1366x768 笔记本上也放得下。
const Size kMinimumWindowSize = Size(1120, 630);

/// 上次窗口尺寸/位置/最大化状态, 启动时恢复。
class WindowBounds {
  const WindowBounds({required this.rect, this.maximized = false});

  final Rect rect;
  final bool maximized;

  String encode() => jsonEncode(<String, dynamic>{
        'left': rect.left,
        'top': rect.top,
        'width': rect.width,
        'height': rect.height,
        'maximized': maximized,
      });

  /// 解析存档; 损坏/越界返回 null, 调用方回退默认 16:9 居中。
  static WindowBounds? decode(String? raw) {
    if (raw == null || raw.isEmpty) return null;
    try {
      final dynamic decoded = jsonDecode(raw);
      if (decoded is! Map) return null;
      double? num_(String key) {
        final dynamic v = decoded[key];
        return v is num && v.isFinite ? v.toDouble() : null;
      }

      final double? left = num_('left');
      final double? top = num_('top');
      final double? width = num_('width');
      final double? height = num_('height');
      if (left == null || top == null || width == null || height == null) {
        return null;
      }
      // 位置离谱 (显示器已拔掉等) 不恢复, 免得窗口开到屏幕外找不回。
      if (left < -16000 || left > 16000 || top < -16000 || top > 16000) {
        return null;
      }
      return WindowBounds(
        rect: Rect.fromLTWH(
          left,
          top,
          width.clamp(kMinimumWindowSize.width, 7680),
          height.clamp(kMinimumWindowSize.height, 4320),
        ),
        maximized: decoded['maximized'] == true,
      );
    } catch (_) {
      return null;
    }
  }
}
