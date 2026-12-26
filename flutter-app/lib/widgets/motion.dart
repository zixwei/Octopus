import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../theme/app_theme.dart';

/// 日常可见动效层 (主人 2026-12-26: v0.1.97 动效看不见, 液态金属没做)。
///
/// 全部有限循环: 液态金属光泽跑 3 轮停、状态呼吸跑数轮停, hover 再触发。
/// 不做无限 repeat, 避免 widget test pumpAndSettle 永不 settle,
/// 也避免桌面端常驻重绘耗电。尊重 reduceMotion 偏好与系统
/// disableAnimations, 关时直接静态呈现。

bool motionReduced(BuildContext context) =>
    GlassScope.of(context).reduceMotion ||
    MediaQuery.maybeDisableAnimationsOf(context) == true;

/// 液态金属表面: 紫银金属渐变 + 一道斜向高光周期性扫过,
/// hover 时高光加速重扫 + 轻微放大, 按下回缩。包在按钮/主卡片外层,
/// child 自带内边距与文字颜色。
class LiquidMetalSurface extends StatefulWidget {
  const LiquidMetalSurface({
    super.key,
    required this.child,
    this.borderRadius = AppRadius.md,
    this.intense = true,
  });

  final Widget child;
  final double borderRadius;

  /// true = 主按钮/选中态的浓金属; false = 主卡片的淡金属。
  final bool intense;

  @override
  State<LiquidMetalSurface> createState() => _LiquidMetalSurfaceState();
}

class _LiquidMetalSurfaceState extends State<LiquidMetalSurface>
    with SingleTickerProviderStateMixin {
  late final AnimationController _sheen = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 2400),
  );
  int _rounds = 0;
  bool _hover = false;
  bool _down = false;
  Offset _spot = const Offset(0.5, 0.5);

  @override
  void initState() {
    super.initState();
    _sheen.addStatusListener(_onStatus);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && !motionReduced(context)) _sheen.forward();
    });
  }

  void _onStatus(AnimationStatus status) {
    if (status != AnimationStatus.completed) return;
    _rounds++;
    if (_rounds < 3 && mounted && !motionReduced(context)) {
      _sheen.forward(from: 0);
    }
  }

  @override
  void dispose() {
    _sheen.removeStatusListener(_onStatus);
    _sheen.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final bool reduce = motionReduced(context);
    final double scale = reduce ? 1.0 : (_down ? 0.97 : (_hover ? 1.03 : 1.0));
    final List<Color> metal = widget.intense
        ? const <Color>[
            Color(0xFF6D28D9),
            Color(0xFFA78BFA),
            Color(0xFFE9E4FF),
            Color(0xFF8B5CFF),
            Color(0xFF5B21B6),
          ]
        : const <Color>[
            Color(0x338B5CFF),
            Color(0x1F38BDF8),
            Color(0x40FFFFFF),
            Color(0x338B5CFF),
          ];
    return MouseRegion(
      onHover: (PointerHoverEvent e) {
        // Aceternity spotlight + React Bits magnetic: 高光跟随光标,
        // 表面朝光标方向轻移 (丝滑微交互, 非布局移位)。
        final RenderBox? box = context.findRenderObject() as RenderBox?;
        if (box == null || !box.hasSize) return;
        final Offset local = box.globalToLocal(e.position);
        setState(() => _spot = Offset(
              (local.dx / box.size.width).clamp(0.0, 1.0),
              (local.dy / box.size.height).clamp(0.0, 1.0),
            ));
      },
      onEnter: (_) {
        setState(() => _hover = true);
        if (!reduce && !_sheen.isAnimating) {
          _rounds = 0;
          _sheen.forward(from: 0);
        }
      },
      onExit: (_) => setState(() {
        _hover = false;
        _down = false;
      }),
      child: Listener(
        onPointerDown: (_) => setState(() => _down = true),
        onPointerUp: (_) => setState(() => _down = false),
        onPointerCancel: (_) => setState(() => _down = false),
        child: AnimatedSlide(
          offset: reduce || !_hover
              ? Offset.zero
              : Offset((_spot.dx - 0.5) * 0.03, (_spot.dy - 0.5) * 0.05),
          duration: const Duration(milliseconds: 220),
          curve: Curves.easeOutCubic,
          child: AnimatedScale(
          scale: scale,
          duration: const Duration(milliseconds: 160),
          curve: Curves.easeOutBack,
          child: AnimatedBuilder(
            animation: _sheen,
            builder: (BuildContext context, Widget? child) {
              final double t = reduce ? 0.5 : _sheen.value;
              return DecoratedBox(
                decoration: BoxDecoration(
                  borderRadius: BorderRadius.circular(widget.borderRadius),
                  gradient: LinearGradient(
                    begin: Alignment(-1.4 + 2.8 * t, -0.6),
                    end: Alignment(0.6 + 2.8 * t, 0.9),
                    colors: metal,
                    stops: widget.intense
                        ? const <double>[0, 0.32, 0.5, 0.68, 1]
                        : const <double>[0, 0.38, 0.52, 1],
                  ),
                  border: Border.all(
                    color: widget.intense
                        ? const Color(0xFFC4B5FD)
                        : AppColors.accent.withValues(alpha: 0.55),
                    width: widget.intense ? 1.2 : 1,
                  ),
                  // spotlight 光斑位置由 _spot 决定 (见 onHover)。
                  boxShadow: <BoxShadow>[
                    BoxShadow(
                      color: AppColors.accent
                          .withValues(alpha: _hover ? 0.45 : 0.28),
                      blurRadius: _hover ? 22 : 14,
                      offset: const Offset(0, 5),
                    ),
                  ],
                ),
                child: child,
              );
            },
            child: widget.child,
          ),
          ),
        ),
      ),
    );
  }
}

/// 状态呼吸光点: 光晕扩散数轮后停在常亮, 状态变化 (颜色变) 时重跑。
class BreathingDot extends StatefulWidget {
  const BreathingDot({super.key, required this.color, this.size = 9});

  final Color color;
  final double size;

  @override
  State<BreathingDot> createState() => _BreathingDotState();
}

class _BreathingDotState extends State<BreathingDot>
    with SingleTickerProviderStateMixin {
  late final AnimationController _c = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 1100),
  );
  int _rounds = 0;

  @override
  void initState() {
    super.initState();
    _c.addStatusListener(_onStatus);
    WidgetsBinding.instance.addPostFrameCallback((_) => _start());
  }

  void _start() {
    if (!mounted || motionReduced(context)) return;
    _rounds = 0;
    _c.forward(from: 0);
  }

  void _onStatus(AnimationStatus status) {
    if (status == AnimationStatus.completed) {
      _rounds++;
      if (_rounds < 6 && mounted && !motionReduced(context)) {
        _c.reverse();
      }
    } else if (status == AnimationStatus.dismissed && _rounds < 6) {
      if (mounted && !motionReduced(context)) _c.forward();
    }
  }

  @override
  void didUpdateWidget(BreathingDot oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.color != widget.color) _start();
  }

  @override
  void dispose() {
    _c.removeStatusListener(_onStatus);
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final bool reduce = motionReduced(context);
    return AnimatedBuilder(
      animation: _c,
      builder: (BuildContext context, Widget? _) {
        final double t = reduce ? 0.6 : _c.value;
        return Container(
          width: widget.size,
          height: widget.size,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: widget.color,
            boxShadow: <BoxShadow>[
              BoxShadow(
                color: widget.color.withValues(alpha: 0.25 + 0.45 * t),
                blurRadius: 4 + 9 * t,
                spreadRadius: 1 + 3.5 * t,
              ),
            ],
          ),
        );
      },
    );
  }
}

/// 列表入场 stagger: 按 index 延迟滑入 + 淡入, 只在首次挂载跑一次。
class StaggerIn extends StatefulWidget {
  const StaggerIn({super.key, required this.index, required this.child});

  final int index;
  final Widget child;

  @override
  State<StaggerIn> createState() => _StaggerInState();
}

class _StaggerInState extends State<StaggerIn>
    with SingleTickerProviderStateMixin {
  late final AnimationController _c = AnimationController(
    vsync: this,
    duration: Duration(milliseconds: 420 + math.min(widget.index, 10) * 55),
  );

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      if (motionReduced(context)) {
        _c.value = 1;
      } else {
        _c.forward();
      }
    });
  }

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final double start =
        (math.min(widget.index, 10) * 55) / _c.duration!.inMilliseconds;
    final Animation<double> eased = CurvedAnimation(
      parent: _c,
      curve: Interval(start.clamp(0.0, 0.9), 1, curve: Curves.easeOutCubic),
    );
    return FadeTransition(
      opacity: eased,
      child: SlideTransition(
        position: Tween<Offset>(
          begin: const Offset(0, 0.14),
          end: Offset.zero,
        ).animate(eased),
        child: widget.child,
      ),
    );
  }
}

/// 页面/面板切换转场: 变为 active 时淡入 + 上滑 + 轻微缩放。
/// 保活栈里每页常驻, 靠 active 翻转重触发, 不销毁 State。
class PageEnter extends StatefulWidget {
  const PageEnter({super.key, required this.active, required this.child});

  final bool active;
  final Widget child;

  @override
  State<PageEnter> createState() => _PageEnterState();
}

class _PageEnterState extends State<PageEnter>
    with SingleTickerProviderStateMixin {
  late final AnimationController _c = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 340),
    value: 1,
  );

  @override
  void didUpdateWidget(PageEnter oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.active && !oldWidget.active && !motionReduced(context)) {
      _c.forward(from: 0);
    }
  }

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final Animation<double> eased =
        CurvedAnimation(parent: _c, curve: Curves.easeOutCubic);
    return FadeTransition(
      opacity: eased,
      child: SlideTransition(
        position: Tween<Offset>(
          begin: const Offset(0.012, 0.02),
          end: Offset.zero,
        ).animate(eased),
        child: ScaleTransition(
          scale: Tween<double>(begin: 0.992, end: 1).animate(eased),
          child: widget.child,
        ),
      ),
    );
  }
}
