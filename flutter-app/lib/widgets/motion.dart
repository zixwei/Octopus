import 'dart:math' as math;

import 'package:flutter/gestures.dart' show PointerHoverEvent;
import 'package:flutter/material.dart';

import '../theme/app_theme.dart';

/// 日常可见动效层 (主人 2026-12-26: v0.1.97 动效看不见; 液金太亮,
/// 只放主按钮, 卡片/pill 恢复克制玻璃)。
///
/// 逐库复刻 (Flutter 原生, 非引 React 库):
/// - React Bits ShinyText/Magnet: 金属光泽扫过文字 / 元素被光标磁吸。
/// - Aceternity UI MovingBorder: 光点沿容器周长行进。
/// - Motion Primitives TextEffect/TransitionPanel: 逐字入场 / 面板转场。
/// - Cult UI Dock: macOS 式 hover 放大, 邻居按距离衰减。
/// - Animate UI SlidingNumber: 数字逐位滚动如里程表。
/// - Libraries.dev MetalFx/BorderBeam: 液态金属光标反射 (只主按钮,
///   降亮) / 柔光束沿边框行进。
/// 全部有限循环, hover 再触发; 不无限 repeat (pumpAndSettle/耗电)。
/// 尊重 reduceMotion 与系统 disableAnimations。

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
    // 主人反馈太亮: 深紫打底, 高光只到淡紫不冲白, 饱和压低。
    final List<Color> metal = widget.intense
        ? const <Color>[
            Color(0xFF3B1470),
            Color(0xFF5B21B6),
            Color(0xFF8B7BC7),
            Color(0xFF6D28D9),
            Color(0xFF2E1065),
          ]
        : const <Color>[
            Color(0x268B5CFF),
            Color(0x1A38BDF8),
            Color(0x26C4B5FD),
            Color(0x268B5CFF),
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
                          .withValues(alpha: _hover ? 0.30 : 0.18),
                      blurRadius: _hover ? 22 : 14,
                      offset: const Offset(0, 5),
                    ),
                  ],
                ),
                child: Stack(
                  children: <Widget>[
                    // MetalFx: 光标处一团柔和反射光, 跟随指针。
                    if (_hover && !reduce)
                      Positioned.fill(
                        child: IgnorePointer(
                          child: DecoratedBox(
                            decoration: BoxDecoration(
                              borderRadius:
                                  BorderRadius.circular(widget.borderRadius),
                              gradient: RadialGradient(
                                center: Alignment(
                                    _spot.dx * 2 - 1, _spot.dy * 2 - 1),
                                radius: 0.9,
                                colors: const <Color>[
                                  Color(0x33E9E4FF),
                                  Color(0x00E9E4FF),
                                ],
                              ),
                            ),
                          ),
                        ),
                      ),
                    child ?? const SizedBox.shrink(),
                  ],
                ),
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

/// React Bits ShinyText 复刻: 一道金属光泽周期扫过文字 (ShaderMask
/// 线性渐变平移), 3 轮停, hover 由父级按钮触发不了时靠入场跑满。
/// 参数对齐原组件: speed=2 (约 2s 一扫), spread 120 度斜向。
class ShinyText extends StatefulWidget {
  const ShinyText(this.text, {super.key, this.style});
  final String text;
  final TextStyle? style;
  @override
  State<ShinyText> createState() => _ShinyTextState();
}

class _ShinyTextState extends State<ShinyText>
    with SingleTickerProviderStateMixin {
  late final AnimationController _c = AnimationController(
      vsync: this, duration: const Duration(milliseconds: 2200));
  int _rounds = 0;
  @override
  void initState() {
    super.initState();
    _c.addStatusListener((AnimationStatus s) {
      if (s == AnimationStatus.completed && ++_rounds < 3 && mounted &&
          !motionReduced(context)) {
        _c.forward(from: 0);
      }
    });
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && !motionReduced(context)) _c.forward();
    });
  }

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (motionReduced(context)) return Text(widget.text, style: widget.style);
    return AnimatedBuilder(
      animation: _c,
      builder: (BuildContext context, Widget? child) {
        final double t = _c.value;
        return ShaderMask(
          blendMode: BlendMode.srcIn,
          shaderCallback: (Rect r) => LinearGradient(
            begin: Alignment(-1.6 + 3.2 * t, -0.4),
            end: Alignment(-0.4 + 3.2 * t, 0.4),
            colors: const <Color>[
              Color(0xFFE9E4FF),
              Color(0xFFFFFFFF),
              Color(0xFFC4B5FD),
              Color(0xFFE9E4FF),
            ],
            stops: const <double>[0, 0.45, 0.6, 1],
          ).createShader(r),
          child: child,
        );
      },
      child: Text(widget.text, style: widget.style),
    );
  }
}

/// React Bits Magnet 复刻: 元素被光标磁吸, 朝指针方向位移
/// (原组件 padding/magnetStrength; 这里位移上限 4px, 离开弹簧回位)。
class Magnet extends StatefulWidget {
  const Magnet({super.key, required this.child, this.strength = 4});
  final Widget child;
  final double strength;
  @override
  State<Magnet> createState() => _MagnetState();
}

class _MagnetState extends State<Magnet> {
  Offset _off = Offset.zero;
  @override
  Widget build(BuildContext context) {
    final bool reduce = motionReduced(context);
    return MouseRegion(
      onHover: reduce
          ? null
          : (PointerHoverEvent e) {
              final RenderBox? box =
                  context.findRenderObject() as RenderBox?;
              if (box == null || !box.hasSize) return;
              final Offset c = box.size.center(Offset.zero);
              final Offset d = box.globalToLocal(e.position) - c;
              setState(() => _off = Offset(
                    (d.dx / box.size.width).clamp(-0.5, 0.5) *
                        2 *
                        widget.strength,
                    (d.dy / box.size.height).clamp(-0.5, 0.5) *
                        2 *
                        widget.strength,
                  ));
            },
      onExit: (_) => setState(() => _off = Offset.zero),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 180),
        curve: Curves.easeOutCubic,
        transform: Matrix4.translationValues(_off.dx, _off.dy, 0),
        child: widget.child,
      ),
    );
  }
}

/// Aceternity UI MovingBorder 复刻: 一颗光点沿圆角矩形周长行进
/// (原组件 duration=3000ms 一圈), 3 圈停, hover 重跑。
class MovingBorder extends StatefulWidget {
  const MovingBorder(
      {super.key, required this.child, this.borderRadius = AppRadius.md});
  final Widget child;
  final double borderRadius;
  @override
  State<MovingBorder> createState() => _MovingBorderState();
}

class _MovingBorderState extends State<MovingBorder>
    with SingleTickerProviderStateMixin {
  late final AnimationController _c = AnimationController(
      vsync: this, duration: const Duration(milliseconds: 3000));
  int _rounds = 0;
  void _run() {
    _rounds = 0;
    if (!motionReduced(context)) _c.forward(from: 0);
  }

  @override
  void initState() {
    super.initState();
    _c.addStatusListener((AnimationStatus s) {
      if (s == AnimationStatus.completed && ++_rounds < 3 && mounted &&
          !motionReduced(context)) {
        _c.forward(from: 0);
      }
    });
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _run();
    });
  }

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return MouseRegion(
      onEnter: (_) => _run(),
      child: AnimatedBuilder(
        animation: _c,
        builder: (BuildContext context, Widget? child) => CustomPaint(
          foregroundPainter: motionReduced(context)
              ? null
              : _PerimeterPainter(
                  t: _c.value,
                  radius: widget.borderRadius,
                  beam: false),
          child: child,
        ),
        child: widget.child,
      ),
    );
  }
}

/// Libraries.dev BorderBeam (border-beam) 复刻: 一段柔光束沿边框
/// 行进并带光晕, 比 MovingBorder 的光点更宽更柔; 3 圈停。
class BorderBeam extends StatefulWidget {
  const BorderBeam(
      {super.key, required this.child, this.borderRadius = AppRadius.small});
  final Widget child;
  final double borderRadius;
  @override
  State<BorderBeam> createState() => _BorderBeamState();
}

class _BorderBeamState extends State<BorderBeam>
    with SingleTickerProviderStateMixin {
  late final AnimationController _c = AnimationController(
      vsync: this, duration: const Duration(milliseconds: 3600));
  int _rounds = 0;
  @override
  void initState() {
    super.initState();
    _c.addStatusListener((AnimationStatus s) {
      if (s == AnimationStatus.completed && ++_rounds < 3 && mounted &&
          !motionReduced(context)) {
        _c.forward(from: 0);
      }
    });
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && !motionReduced(context)) _c.forward();
    });
  }

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: _c,
      builder: (BuildContext context, Widget? child) => CustomPaint(
        foregroundPainter: motionReduced(context)
            ? null
            : _PerimeterPainter(
                t: _c.value, radius: widget.borderRadius, beam: true),
        child: child,
      ),
      child: widget.child,
    );
  }
}

class _PerimeterPainter extends CustomPainter {
  const _PerimeterPainter(
      {required this.t, required this.radius, required this.beam});
  final double t;
  final double radius;
  final bool beam;
  @override
  void paint(Canvas canvas, Size size) {
    final RRect rr = RRect.fromRectAndRadius(
        Offset.zero & size, Radius.circular(radius));
    final Path path = Path()..addRRect(rr);
    final metric = path.computeMetrics().first;
    final double len = metric.length;
    final double seg = beam ? len * 0.22 : len * 0.045;
    final double start = t * len;
    final Paint glow = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = beam ? 2.4 : 2
      ..strokeCap = StrokeCap.round
      ..color = AppColors.accent.withValues(alpha: beam ? 0.55 : 0.9)
      ..maskFilter = MaskFilter.blur(BlurStyle.normal, beam ? 5 : 3);
    // 段跨过起点时拆两段画。
    void drawSeg(double a, double b) {
      if (b > a) canvas.drawPath(metric.extractPath(a, b), glow);
    }

    if (start + seg <= len) {
      drawSeg(start, start + seg);
    } else {
      drawSeg(start, len);
      drawSeg(0, start + seg - len);
    }
  }

  @override
  bool shouldRepaint(_PerimeterPainter old) =>
      old.t != t || old.radius != radius || old.beam != beam;
}

/// Motion Primitives TextEffect (per=char, preset=slide) 复刻:
/// 逐字淡入+上滑, 字间隔 28ms; 文本变化重跑。
class TextEffect extends StatefulWidget {
  const TextEffect(this.text, {super.key, this.style});
  final String text;
  final TextStyle? style;
  @override
  State<TextEffect> createState() => _TextEffectState();
}

class _TextEffectState extends State<TextEffect>
    with SingleTickerProviderStateMixin {
  late AnimationController _c;
  @override
  void initState() {
    super.initState();
    _c = AnimationController(
        vsync: this,
        duration: Duration(
            milliseconds: 320 + math.min(widget.text.length, 24) * 28));
    WidgetsBinding.instance.addPostFrameCallback((_) => _start());
  }

  void _start() {
    if (!mounted) return;
    if (motionReduced(context)) {
      _c.value = 1;
    } else {
      _c.forward(from: 0);
    }
  }

  @override
  void didUpdateWidget(TextEffect old) {
    super.didUpdateWidget(old);
    if (old.text != widget.text) _start();
  }

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Semantics(
      label: widget.text,
      child: LayoutBuilder(
        builder: (BuildContext context, BoxConstraints constraints) {
          // B2: restore truncation the old Text(maxLines:1, ellipsis) had.
          // Measure with TextPainter and drop trailing chars + ellipsis
          // until it fits; FittedBox below is the safety net.
          List<String> chars =
              widget.text.runes.map(String.fromCharCode).toList();
          if (constraints.maxWidth.isFinite && chars.length > 1) {
            double widthOf(List<String> cs) {
              final TextPainter tp = TextPainter(
                text: TextSpan(text: cs.join(), style: widget.style),
                maxLines: 1,
                textDirection: Directionality.of(context),
              )..layout();
              return tp.width;
            }

            bool truncated = false;
            while (chars.length > 1 &&
                widthOf(<String>[...chars, if (truncated) '…']) >
                    constraints.maxWidth) {
              chars = chars.sublist(0, chars.length - 1);
              truncated = true;
            }
            if (truncated) chars = <String>[...chars, '…'];
          }
          return FittedBox(
            fit: BoxFit.scaleDown,
            alignment: Alignment.centerLeft,
            child: AnimatedBuilder(
              animation: _c,
              builder: (BuildContext context, Widget? _) => Row(
                mainAxisSize: MainAxisSize.min,
                children: <Widget>[
                  for (int i = 0; i < chars.length; i++)
              Builder(builder: (BuildContext context) {
                final double start = chars.length <= 1
                    ? 0
                    : (i / chars.length) * 0.55;
                final double v = Interval(start, math.min(start + 0.45, 1),
                        curve: Curves.easeOutCubic)
                    .transform(_c.value);
                return Opacity(
                  opacity: v,
                  child: Transform.translate(
                    offset: Offset(0, (1 - v) * 7),
                    child: Text(chars[i], style: widget.style),
                  ),
                );
                    }),
                ],
              ),
            ),
          );
        },
      ),
    );
  }
}

/// Cult UI Dock 复刻: hover 的一项放大, 邻居按距离高斯衰减
/// (macOS Dock magnification)。同组 DockItem 共享 hover 索引。
final ValueNotifier<int?> _dockHover = ValueNotifier<int?>(null);

class DockItem extends StatelessWidget {
  const DockItem({super.key, required this.index, required this.child});
  final int index;
  final Widget child;
  @override
  Widget build(BuildContext context) {
    final bool reduce = motionReduced(context);
    return MouseRegion(
      onEnter: reduce ? null : (_) => _dockHover.value = index,
      onExit: reduce
          ? null
          : (_) {
              if (_dockHover.value == index) _dockHover.value = null;
            },
      child: ValueListenableBuilder<int?>(
        valueListenable: _dockHover,
        builder: (BuildContext context, int? hover, Widget? child) {
          double scale = 1;
          if (hover != null && !reduce) {
            final double d = (index - hover).abs().toDouble();
            scale = 1 + 0.16 * math.exp(-d * d / 1.4);
          }
          return AnimatedScale(
            scale: scale,
            duration: const Duration(milliseconds: 170),
            curve: Curves.easeOutCubic,
            child: child,
          );
        },
        child: child,
      ),
    );
  }
}

/// Animate UI SlidingNumber 复刻: 每位数字在轮子上滚到新值
/// (原组件 spring stiffness 200/damping 20/mass 0.4; 这里
/// easeOutCubic 420ms 纵向滚动, reduced-motion 直接换)。
class SlidingNumber extends StatelessWidget {
  const SlidingNumber(this.value, {super.key, this.style});
  final int value;
  final TextStyle? style;
  @override
  Widget build(BuildContext context) {
    final String s = value.toString();
    final bool reduce = motionReduced(context);
    return Semantics(
      label: s,
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          for (int i = 0; i < s.length; i++)
            ClipRect(
              child: AnimatedSwitcher(
                duration: reduce
                    ? Duration.zero
                    : const Duration(milliseconds: 420),
                transitionBuilder: (Widget child, Animation<double> anim) {
                  final Animation<Offset> slide = Tween<Offset>(
                    begin: const Offset(0, 0.9),
                    end: Offset.zero,
                  ).animate(
                      CurvedAnimation(parent: anim, curve: Curves.easeOutCubic));
                  return SlideTransition(position: slide, child: child);
                },
                child: Text(s[i],
                    key: ValueKey<String>('$i-${s[i]}'), style: style),
              ),
            ),
        ],
      ),
    );
  }
}
