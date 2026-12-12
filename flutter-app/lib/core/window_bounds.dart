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
      // 位置离谱先粗筛掉; 拔屏后落在不存在的屏上 (如 left=1920) 靠恢复前的
      // clampToVisibleAreas 按当前显示器可见区校验, 这里的粗筛查不出来。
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

  /// 恢复前按当前显示器可见区 (工作区) 校验位置:
  /// - 与任一可见区有交叠: 钳进交叠最大的那块, 半截在屏外也拉回全可见
  ///   (含负坐标的左侧副屏, 交叠成立就原样保留);
  /// - 与所有可见区都无交叠 (第二屏已拔掉, 坐标落在不存在的屏上):
  ///   钳回主屏可见区 [primaryArea] 内, 没给主屏时钳进第一块可见区;
  /// - 窗口比目标可见区大: 尺寸一并缩到放得下。
  /// [visibleAreas] 为空或全是无效矩形 (拿不到显示器信息) 返回 null,
  /// 调用方回退默认 16:9 居中, 不把窗口放到看不见的地方。
  WindowBounds? clampToVisibleAreas(
    List<Rect> visibleAreas, {
    Rect? primaryArea,
  }) {
    final List<Rect> areas =
        visibleAreas.where((Rect a) => a.width > 0 && a.height > 0).toList();
    if (areas.isEmpty) return null;
    Rect? best;
    double bestOverlap = 0;
    for (final Rect area in areas) {
      final Rect overlap = rect.intersect(area);
      if (overlap.width <= 0 || overlap.height <= 0) continue;
      final double overlapArea = overlap.width * overlap.height;
      if (overlapArea > bestOverlap) {
        bestOverlap = overlapArea;
        best = area;
      }
    }
    final Rect target = best ??
        (primaryArea != null && primaryArea.width > 0 && primaryArea.height > 0
            ? primaryArea
            : areas.first);
    final double width = rect.width.clamp(0, target.width);
    final double height = rect.height.clamp(0, target.height);
    return WindowBounds(
      rect: Rect.fromLTWH(
        rect.left.clamp(target.left, target.right - width),
        rect.top.clamp(target.top, target.bottom - height),
        width,
        height,
      ),
      maximized: maximized,
    );
  }
}
