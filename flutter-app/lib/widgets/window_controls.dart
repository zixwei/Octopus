import 'package:flutter/material.dart';
import 'package:window_manager/window_manager.dart';
import '../core/l10n.dart';


/// 窗口控制按钮: 最小化 / 最大化-还原 / 关闭。
///
/// 无边框窗口 (TitleBarStyle.hidden) 没有系统标题栏, 这组按钮以覆盖层
/// 固定在窗口右上角, 所有页面 (含登录、启动、报错页) 都能关窗/最小化。
/// 关闭按钮悬停红色, 其余悬停浅色高亮, 与 Windows 原生标题栏一致。
class WindowControls extends StatefulWidget {
  const WindowControls({
    super.key,
    this.onMinimize,
    this.onToggleMaximize,
    this.onClose,
  });

  /// 以下回调仅供测试注入, 生产环境走 windowManager。
  final VoidCallback? onMinimize;
  final VoidCallback? onToggleMaximize;
  final VoidCallback? onClose;

  /// 三个按钮总宽, 标题栏内容需给它留位, 避免被覆盖。
  static const double totalWidth = 46 * 3;
  static const double height = 36;

  @override
  State<WindowControls> createState() => _WindowControlsState();
}

class _WindowControlsState extends State<WindowControls> with WindowListener {
  bool _maximized = false;

  @override
  void initState() {
    super.initState();
    windowManager.addListener(this);
    _syncMaximized();
  }

  @override
  void dispose() {
    windowManager.removeListener(this);
    super.dispose();
  }

  Future<void> _syncMaximized() async {
    try {
      final bool maximized = await windowManager.isMaximized();
      if (mounted && maximized != _maximized) {
        setState(() => _maximized = maximized);
      }
    } catch (_) {
      // 非桌面环境 (测试) 拿不到窗口状态, 按未最大化显示。
    }
  }

  @override
  void onWindowMaximize() {
    if (mounted) setState(() => _maximized = true);
  }

  @override
  void onWindowUnmaximize() {
    if (mounted) setState(() => _maximized = false);
  }

  Future<void> _toggleMaximize() async {
    if (widget.onToggleMaximize != null) {
      widget.onToggleMaximize!();
      return;
    }
    if (await windowManager.isMaximized()) {
      await windowManager.unmaximize();
    } else {
      await windowManager.maximize();
    }
  }

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      width: WindowControls.totalWidth,
      height: WindowControls.height,
      child: Row(
        children: <Widget>[
          _CaptionButton(
            tooltip: tr('最小化'),
            icon: Icons.remove,
            onPressed: widget.onMinimize ?? () => windowManager.minimize(),
          ),
          _CaptionButton(
            tooltip: _maximized ? tr('还原') : tr('最大化'),
            icon: _maximized ? Icons.filter_none : Icons.crop_square,
            iconSize: _maximized ? 13 : 14,
            onPressed: _toggleMaximize,
          ),
          _CaptionButton(
            tooltip: tr('关闭'),
            icon: Icons.close,
            isClose: true,
            onPressed: widget.onClose ?? () => windowManager.close(),
          ),
        ],
      ),
    );
  }
}

class _CaptionButton extends StatefulWidget {
  const _CaptionButton({
    required this.tooltip,
    required this.icon,
    required this.onPressed,
    this.iconSize = 16,
    this.isClose = false,
  });

  final String tooltip;
  final IconData icon;
  final VoidCallback onPressed;
  final double iconSize;
  final bool isClose;

  @override
  State<_CaptionButton> createState() => _CaptionButtonState();
}

class _CaptionButtonState extends State<_CaptionButton> {
  bool _hovered = false;

  @override
  Widget build(BuildContext context) {
    // 常显且跟应用亮度走: 夜间浅色图标 + 半透明深底; 日间米白底上
    // 深色图标 + 透明底, 悬停淡紫底。跟应用主题不跟系统主题
    // (系统浅色 + 应用深色时旧逻辑图标隐形的教训)。
    final bool dark = Theme.of(context).brightness == Brightness.dark;
    final Color background;
    final Color iconColor;
    if (_hovered && widget.isClose) {
      // Windows 原生关闭按钮悬停红。
      background = const Color(0xFFE81123);
      iconColor = Colors.white;
    } else if (_hovered) {
      background =
          dark ? const Color(0x33FFFFFF) : const Color(0x268B5CFF);
      iconColor = dark ? Colors.white : const Color(0xFF241E33);
    } else {
      background =
          dark ? const Color(0x5908090A) : Colors.transparent;
      iconColor = dark ? const Color(0xE6FFFFFF) : const Color(0xE6241E33);
    }
    // 不包 Tooltip: 真机悬浮时 Tooltip 在按钮下方绘制深色块遮挡
    // (2026-12-13 v0.1.30 截图), 窗口按钮图标自明, 无障碍走 Semantics。
    return Semantics(
      label: widget.tooltip,
      button: true,
      child: MouseRegion(
        onEnter: (_) => setState(() => _hovered = true),
        onExit: (_) => setState(() => _hovered = false),
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: widget.onPressed,
          child: Container(
            width: 46,
            height: WindowControls.height,
            color: background,
            alignment: Alignment.center,
            child: Icon(widget.icon, size: widget.iconSize, color: iconColor),
          ),
        ),
      ),
    );
  }
}
