import 'dart:ui' as ui;

import 'package:flutter/material.dart';

/// 设计 token: 颜色。
class AppColors {
  AppColors._();

  static const Color darkBackground = Color(0xFF060913);
  static const Color darkSurface = Color(0xFF10172B);
  static const Color darkBorder = Color(0x2E8B7CFF);
  // 紫罗兰主色 + 青蓝辅色 (主人 2026-12-12 选定, 替换翡翠绿)。
  static const Color accent = Color(0xFF8B5CFF);

  /// 顶栏组织名等小字文本用的安全紫: accent #8B5CFF 在顶栏带
  /// 最坏叠加口径下暗 3.72 / 亮 3.22, 低于 WCAG AA 4.5。
  /// 暗色提亮、亮色加深后同口径约 6.8 / 7.0。
  static const Color accentTextDark = Color(0xFFB79CFF);
  static const Color accentTextLight = Color(0xFF5B21B6);
  static const Color accentMuted = Color(0x408B5CFF);
  static const Color accentCyan = Color(0xFF38BDF8);
  // 毛玻璃: 半透明面板 + 1px 浅色边框; 关闭毛玻璃时用 darkSurface 实色。
  static const Color brandNavy = Color(0xFF1C1366);
  static const Color brandPurple = Color(0xFF965CFF);
  static const Color glassFillDark = Color(0x147C6CFF);
  static const Color glassBorderDark = Color(0x2E9D8CFF);
  static const Color statusGreen = Color(0xFF22C55E);
  static const Color statusYellow = Color(0xFFFACC15);
  static const Color statusAmber = Color(0xFFF59E0B);
  static const Color statusRed = Color(0xFFEF4444);
  static const double glassBlurSigma = 18;
  static const Color textPrimaryDark = Color(0xFFF6F7FF);
  static const Color textSecondaryDark = Color(0xFFA7AED6);
  // 日间模式 (主人 2026-12-13 定): 米白主体, 紫罗兰主按钮, 青蓝点缀。
  static const Color lightBackground = Color(0xFFF7F3EA);
  static const Color lightSurface = Color(0xFFFFFDF7);
  static const Color lightBorder = Color(0x2E8B5CFF);
  static const Color textPrimaryLight = Color(0xFF241E33);
  // 日间次字须在渐变暗角 + 光晕峰值 + 毛玻璃卡片紫端的最坏叠加下
  // 仍达 WCAG AA 4.5 (旧 #6B6580 最坏 3.89, wuse 复核 F1);
  // #4F4966 最坏约 4.98, 与主字 #241E33 层级仍分明。
  static const Color textSecondaryLight = Color(0xFF4F4966);
  static const Color error = Color(0xFFE05B4F);
  // 日间毛玻璃/次要按钮: 米白深一号底 + 深色字, 悬停边框变紫。
  static const Color glassFillLight = Color(0x1F8B5CFF);
  static const Color glassBorderLight = Color(0x338B5CFF);
  static const Color secondaryButtonLight = Color(0xFFEFE7D8);

  /// 按当前亮度取毛玻璃填充/边框, 各页不再硬编码深色版。
  static Color glassFill(BuildContext context) =>
      Theme.of(context).brightness == Brightness.dark
          ? glassFillDark
          : glassFillLight;
  static Color glassBorder(BuildContext context) =>
      Theme.of(context).brightness == Brightness.dark
          ? glassBorderDark
          : glassBorderLight;

  /// Logo 随模式切换: 夜间深底版 / 日间米白版 (紫圈四点不变)。
  static String logoAsset(BuildContext context) =>
      Theme.of(context).brightness == Brightness.dark
          ? 'assets/octopus-mark.png'
          : 'assets/octopus-mark-day.png';
}

/// 设计 token: 圆角。
class AppRadius {
  AppRadius._();

  static const double small = 12;
  static const double large = 20;
  // 语义别名: md=12 (与 large 同值)。
  static const double md = large;
}

/// 设计 token: 4px 间距网格。
class AppSpacing {
  AppSpacing._();

  static const double unit = 4;
  static const double x1 = unit;
  static const double x2 = unit * 2;
  static const double x3 = unit * 3;
  static const double x4 = unit * 4;
  static const double x6 = unit * 6;
  static const double x8 = unit * 8;
  // 语义别名: xs=4, sm=8, md=12, lg=16。
  static const double xs = x1;
  static const double sm = x2;
  static const double md = x3;
  static const double lg = x4;
}

/// 数字展示统一使用 tabular-nums, 避免数字跳动。
class AppTextStyles {
  AppTextStyles._();

  static const TextStyle tabularNumbers = TextStyle(
    fontFeatures: <FontFeature>[FontFeature.tabularFigures()],
  );
}

/// 深色/浅色主题构建。
class AppTheme {
  AppTheme._();

  static const String fontFamily = 'Inter';

  /// 仅适配简体中文与英文: 英文优先 Inter, 汉字统一回退到简体中文字体,
  /// 避免 Windows 英文/混合区域下 DirectWrite 混用日文或繁体字体导致粗细不一与繁体字形。
  static const List<String> fontFamilyFallback = <String>[
    'Microsoft YaHei UI',
    'Microsoft YaHei',
    'PingFang SC',
    'Noto Sans CJK SC',
    'Segoe UI',
  ];

  static ThemeData get dark => _buildTheme(
        brightness: Brightness.dark,
        surface: AppColors.darkSurface,
        border: AppColors.darkBorder,
        textPrimary: AppColors.textPrimaryDark,
        textSecondary: AppColors.textSecondaryDark,
      );

  static ThemeData get light => _buildTheme(
        brightness: Brightness.light,
        surface: AppColors.lightSurface,
        border: AppColors.lightBorder,
        textPrimary: AppColors.textPrimaryLight,
        textSecondary: AppColors.textSecondaryLight,
      );

  static ThemeData _buildTheme({
    required Brightness brightness,
    required Color surface,
    required Color border,
    required Color textPrimary,
    required Color textSecondary,
  }) {
    final ColorScheme colorScheme = ColorScheme.fromSeed(
      seedColor: AppColors.accent,
      brightness: brightness,
    ).copyWith(
      primary: AppColors.accent,
      onPrimary: Colors.white,
      secondary: AppColors.accentCyan,
      onSecondary: AppColors.darkBackground,
      surface: surface,
      onSurface: textPrimary,
      error: AppColors.error,
    );

    final TextTheme textTheme = TextTheme(
      titleLarge: TextStyle(
        fontFamily: fontFamily,
        fontFamilyFallback: fontFamilyFallback,
        fontWeight: FontWeight.w700,
        fontSize: 28,
        height: 1.25,
        letterSpacing: -0.5,
        color: textPrimary,
      ),
      titleMedium: TextStyle(
        fontFamily: fontFamily,
        fontFamilyFallback: fontFamilyFallback,
        fontWeight: FontWeight.w700,
        fontSize: 17,
        height: 1.35,
        color: textPrimary,
      ),
      bodyMedium: TextStyle(
        fontFamily: fontFamily,
        fontFamilyFallback: fontFamilyFallback,
        fontWeight: FontWeight.w400,
        fontSize: 14.5,
        height: 1.6,
        color: textPrimary,
      ),
      labelMedium: TextStyle(
        fontFamily: fontFamily,
        fontFamilyFallback: fontFamilyFallback,
        fontWeight: FontWeight.w500,
        fontSize: 12,
        height: 1.5,
        color: textSecondary,
      ),
    );

    return ThemeData(
      useMaterial3: true,
      brightness: brightness,
      // 背景只在根节点画一次 (MaterialApp.builder 的统一底色渐变 +
      // 光晕), 各页 Scaffold/AppBar/侧栏一律透明叠加; 谁再涂实色,
      // 谁就和顶栏/侧栏之间切出一道硬边 (夜间割裂根因)。
      scaffoldBackgroundColor: Colors.transparent,
      colorScheme: colorScheme,
      fontFamily: fontFamily,
        fontFamilyFallback: fontFamilyFallback,
      textTheme: textTheme,
      dividerColor: border,
      splashFactory: NoSplash.splashFactory,
      shadowColor: Colors.transparent,
      cardTheme: CardThemeData(
        color: surface,
        elevation: 0,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AppRadius.large),
          side: BorderSide(color: border, width: 1),
        ),
        margin: EdgeInsets.zero,
      ),
      appBarTheme: AppBarTheme(
        backgroundColor: Colors.transparent,
        foregroundColor: textPrimary,
        elevation: 0,
        scrolledUnderElevation: 0,
        surfaceTintColor: Colors.transparent,
      ),
      navigationRailTheme: NavigationRailThemeData(
        backgroundColor: Colors.transparent,
        indicatorColor: AppColors.accent,
        indicatorShape: const StadiumBorder(),
        selectedIconTheme: const IconThemeData(color: Colors.white, size: 24),
        unselectedIconTheme: IconThemeData(color: textSecondary, size: 22),
        selectedLabelTextStyle: TextStyle(
          fontFamily: fontFamily,
        fontFamilyFallback: fontFamilyFallback,
          color: textPrimary,
          fontSize: 12,
          fontWeight: FontWeight.w700,
        ),
        unselectedLabelTextStyle: TextStyle(
          fontFamily: fontFamily,
        fontFamilyFallback: fontFamilyFallback,
          color: textSecondary,
          fontSize: 12,
        ),
      ),
      inputDecorationTheme: InputDecorationTheme(
        filled: true,
        fillColor: surface,
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(AppRadius.small),
          borderSide: BorderSide(color: border, width: 0.5),
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(AppRadius.small),
          borderSide: BorderSide(color: border, width: 0.5),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(AppRadius.small),
          borderSide: const BorderSide(color: AppColors.accent, width: 0.5),
        ),
        labelStyle: TextStyle(color: textSecondary, fontFamily: fontFamily, fontFamilyFallback: fontFamilyFallback),
        hintStyle: TextStyle(color: textSecondary, fontFamily: fontFamily, fontFamilyFallback: fontFamilyFallback),
      ),
      elevatedButtonTheme: ElevatedButtonThemeData(
        style: ElevatedButton.styleFrom(
          backgroundColor: AppColors.accent,
          foregroundColor: Colors.white,
          elevation: 0,
          shadowColor: Colors.transparent,
          shape: const RoundedRectangleBorder(
            borderRadius: BorderRadius.all(Radius.circular(999)),
          ),
          textStyle: const TextStyle(fontFamily: fontFamily,
        fontFamilyFallback: fontFamilyFallback, fontSize: 14, fontWeight: FontWeight.w600),
          padding: const EdgeInsets.symmetric(horizontal: 22, vertical: 14),
        ),
      ),
      filledButtonTheme: FilledButtonThemeData(
        style: FilledButton.styleFrom(
          backgroundColor: AppColors.accent,
          foregroundColor: Colors.white,
          elevation: 0,
          shape: const StadiumBorder(),
          textStyle: const TextStyle(fontFamily: fontFamily,
        fontFamilyFallback: fontFamilyFallback, fontSize: 14, fontWeight: FontWeight.w700),
          padding: const EdgeInsets.symmetric(horizontal: 22, vertical: 14),
        ),
      ),
      // 次要按钮: 日间米白深一号底 + 深色字, 悬停边框变紫 (主人定);
      // 夜间保持透明底。主按钮 (Elevated/Filled) 两模式均为紫罗兰。
      textButtonTheme: TextButtonThemeData(
        style: ButtonStyle(
          foregroundColor: WidgetStatePropertyAll<Color>(textPrimary),
          textStyle: const WidgetStatePropertyAll<TextStyle>(TextStyle(
            fontFamily: fontFamily,
            fontFamilyFallback: fontFamilyFallback,
            fontSize: 13.5,
            fontWeight: FontWeight.w500,
          )),
          backgroundColor: brightness == Brightness.light
              ? const WidgetStatePropertyAll<Color>(
                  AppColors.secondaryButtonLight)
              : null,
          side: WidgetStateProperty.resolveWith<BorderSide?>(
            (Set<WidgetState> states) => BorderSide(
              color: states.contains(WidgetState.hovered)
                  ? AppColors.accent
                  : border,
              width: 1,
            ),
          ),
          shape: WidgetStatePropertyAll<OutlinedBorder>(
            RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(AppRadius.small),
            ),
          ),
        ),
      ),
      outlinedButtonTheme: OutlinedButtonThemeData(
        style: ButtonStyle(
          foregroundColor: WidgetStatePropertyAll<Color>(textPrimary),
          textStyle: const WidgetStatePropertyAll<TextStyle>(TextStyle(
            fontFamily: fontFamily,
            fontFamilyFallback: fontFamilyFallback,
            fontSize: 13.5,
            fontWeight: FontWeight.w500,
          )),
          backgroundColor: brightness == Brightness.light
              ? const WidgetStatePropertyAll<Color>(
                  AppColors.secondaryButtonLight)
              : null,
          side: WidgetStateProperty.resolveWith<BorderSide?>(
            (Set<WidgetState> states) => BorderSide(
              color: states.contains(WidgetState.hovered)
                  ? AppColors.accent
                  : border,
              width: 1,
            ),
          ),
          shape: const WidgetStatePropertyAll<OutlinedBorder>(
              StadiumBorder()),
          padding: const WidgetStatePropertyAll<EdgeInsetsGeometry>(
            EdgeInsets.symmetric(horizontal: 20, vertical: 12),
          ),
        ),
      ),
      dialogTheme: DialogThemeData(
        backgroundColor: surface,
        elevation: 0,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AppRadius.large),
          side: BorderSide(color: border),
        ),
      ),
      chipTheme: ChipThemeData(
        backgroundColor: surface,
        side: BorderSide(color: border),
        labelStyle: TextStyle(
          color: textPrimary,
          fontFamily: fontFamily,
          fontFamilyFallback: fontFamilyFallback,
          fontSize: 13,
          fontWeight: FontWeight.w500,
        ),
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(999),
        ),
      ),
      snackBarTheme: SnackBarThemeData(
        backgroundColor: surface,
        contentTextStyle: TextStyle(color: textPrimary, fontFamily: fontFamily, fontFamilyFallback: fontFamilyFallback),
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AppRadius.small),
          side: BorderSide(color: border, width: 0.5),
        ),
        behavior: SnackBarBehavior.floating,
      ),
      // Tooltip 必须跟主题走: 不设时 Material 3 默认 inverseSurface,
      // 深色主题下是浅色底, 悬浮窗口按钮时在下方弹出一个白框
      // (真机 0.1.22 实测)。统一 surface 底 + 主文字色 + 主题边框。
      tooltipTheme: TooltipThemeData(
        decoration: BoxDecoration(
          color: surface,
          border: Border.all(color: border),
          borderRadius: BorderRadius.circular(8),
        ),
        textStyle: TextStyle(
          color: textPrimary,
          fontFamily: fontFamily,
        fontFamilyFallback: fontFamilyFallback,
          fontSize: 12,
        ),
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      ),
      iconTheme: IconThemeData(color: textPrimary),
      dividerTheme: DividerThemeData(color: border, thickness: 0.5, space: 0.5),
    );
  }
}

/// 外观开关 (设置面板"外观"组): 毛玻璃 / 减少动态 / 紧凑列表。
class GlassScope extends InheritedWidget {
  const GlassScope({
    super.key,
    required this.glass,
    required this.reduceMotion,
    required this.compact,
    required super.child,
  });

  final bool glass;
  final bool reduceMotion;
  final bool compact;

  static GlassScope of(BuildContext context) {
    return context.dependOnInheritedWidgetOfExactType<GlassScope>() ??
        const GlassScope(
          glass: true,
          reduceMotion: false,
          compact: false,
          child: SizedBox.shrink(),
        );
  }

  @override
  bool updateShouldNotify(GlassScope oldWidget) =>
      glass != oldWidget.glass ||
      reduceMotion != oldWidget.reduceMotion ||
      compact != oldWidget.compact;
}

/// 毛玻璃面板: 半透明 + blur(12) + 1px 浅色边框 + 对角高光; 关毛玻璃 = 实色。
class GlassPanel extends StatelessWidget {
  const GlassPanel({
    super.key,
    required this.child,
    this.padding = const EdgeInsets.all(AppSpacing.md),
    this.radius = AppRadius.large,
  });

  final Widget child;
  final EdgeInsetsGeometry padding;
  final double radius;

  @override
  Widget build(BuildContext context) {
    final bool glass = GlassScope.of(context).glass;
    final bool dark = Theme.of(context).brightness == Brightness.dark;
    final BorderRadius br = BorderRadius.circular(radius);
    final Widget box = DecoratedBox(
      decoration: BoxDecoration(
        boxShadow: const <BoxShadow>[
          BoxShadow(color: Color(0x1A5B4DFF), blurRadius: 24, offset: Offset(0, 8)),
        ],
        borderRadius: br,
        border: Border.all(color: AppColors.glassBorder(context), width: 1),
        color: glass ? null : (dark ? AppColors.darkSurface : AppColors.lightSurface),
        gradient: glass
            ? LinearGradient(
                begin: Alignment.topLeft,
                end: Alignment.bottomRight,
                colors: dark
                    ? const <Color>[Color(0x1F7C6CFF), Color(0x0F38BDF8)]
                    : const <Color>[Color(0x1FFFFFFF), Color(0x0F8B5CFF)],
              )
            : null,
      ),
      child: Padding(padding: padding, child: child),
    );
    if (!glass) return box;
    return ClipRRect(
      borderRadius: br,
      child: BackdropFilter(
        filter: ui.ImageFilter.blur(
          sigmaX: AppColors.glassBlurSigma,
          sigmaY: AppColors.glassBlurSigma,
        ),
        child: box,
      ),
    );
  }
}

/// 按下缩放 0.95 (100ms) + hover 微动 (180ms); 用 transform, 不产生布局移位。
class PressScale extends StatefulWidget {
  const PressScale({
    super.key,
    required this.child,
    this.onTap,
    this.onSecondaryTapDown,
  });

  final Widget child;
  final VoidCallback? onTap;
  final GestureTapDownCallback? onSecondaryTapDown;

  @override
  State<PressScale> createState() => _PressScaleState();
}

class _PressScaleState extends State<PressScale> {
  bool _down = false;
  bool _hover = false;

  @override
  Widget build(BuildContext context) {
    final bool reduce = GlassScope.of(context).reduceMotion;
    final bool enabled = widget.onTap != null;
    final double scale = _down ? 0.95 : (_hover && enabled && !reduce ? 1.01 : 1.0);
    return MouseRegion(
      cursor: enabled ? SystemMouseCursors.click : MouseCursor.defer,
      onEnter: (_) => setState(() => _hover = true),
      onExit: (_) => setState(() => _hover = false),
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTapDown: enabled ? (_) => setState(() => _down = true) : null,
        onTapUp: enabled ? (_) => setState(() => _down = false) : null,
        onTapCancel: enabled ? () => setState(() => _down = false) : null,
        onTap: widget.onTap,
        onSecondaryTapDown: widget.onSecondaryTapDown,
        child: AnimatedScale(
          scale: scale,
          duration: Duration(milliseconds: _down ? 100 : 180),
          child: widget.child,
        ),
      ),
    );
  }
}

/// 空状态: 大图标光晕圆 + 标题 + 说明, 各页统一。
class EmptyState extends StatelessWidget {
  const EmptyState({super.key, required this.icon, required this.title, this.hint});
  final IconData icon;
  final String title;
  final String? hint;
  @override
  Widget build(BuildContext context) {
    final TextTheme text = Theme.of(context).textTheme;
    return Center(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Container(
            width: 84, height: 84,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              gradient: const LinearGradient(colors: <Color>[Color(0x405B4DFF), Color(0x2638BDF8)]),
              border: Border.fromBorderSide(BorderSide(color: AppColors.glassBorder(context))),
            ),
            child: Icon(icon, size: 38, color: AppColors.brandPurple),
          ),
          const SizedBox(height: AppSpacing.lg),
          Text(title, style: text.titleMedium, textAlign: TextAlign.center),
          if (hint != null) ...<Widget>[
            const SizedBox(height: AppSpacing.sm),
            Text(hint!, style: text.labelMedium, textAlign: TextAlign.center),
          ],
        ],
      ),
    );
  }
}
