import 'dart:ui' as ui;

import 'package:flutter/material.dart';

/// 设计 token: 颜色。
class AppColors {
  AppColors._();

  static const Color darkBackground = Color(0xFF0B0E13);
  static const Color darkSurface = Color(0xFF12161E);
  static const Color darkBorder = Color(0x14FFFFFF);
  // 翡翠绿 accent (定样 v3), 固定不可改。
  static const Color accent = Color(0xFF22C55E);
  static const Color accentMuted = Color(0x2422C55E);
  // 毛玻璃: 半透明面板 + 1px 浅色边框; 关闭毛玻璃时用 darkSurface 实色。
  static const Color glassFillDark = Color(0x0FFFFFFF);
  static const Color glassBorderDark = Color(0x1AFFFFFF);
  static const Color statusAmber = Color(0xFFF59E0B);
  static const Color statusRed = Color(0xFFEF4444);
  static const double glassBlurSigma = 12;
  static const Color textPrimaryDark = Color(0xFFF2F4F7);
  static const Color textSecondaryDark = Color(0xFF9AA3B2);
  static const Color lightBackground = Color(0xFFFAFAFA);
  static const Color lightSurface = Color(0xFFFFFFFF);
  static const Color lightBorder = Color(0x1F08090A);
  static const Color textPrimaryLight = Color(0xFF08090A);
  static const Color textSecondaryLight = Color(0x9908090A);
  static const Color error = Color(0xFFE05B4F);
}

/// 设计 token: 圆角。
class AppRadius {
  AppRadius._();

  static const double small = 10;
  static const double large = 16;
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

  static ThemeData get dark => _buildTheme(
        brightness: Brightness.dark,
        background: AppColors.darkBackground,
        surface: AppColors.darkSurface,
        border: AppColors.darkBorder,
        textPrimary: AppColors.textPrimaryDark,
        textSecondary: AppColors.textSecondaryDark,
      );

  static ThemeData get light => _buildTheme(
        brightness: Brightness.light,
        background: AppColors.lightBackground,
        surface: AppColors.lightSurface,
        border: AppColors.lightBorder,
        textPrimary: AppColors.textPrimaryLight,
        textSecondary: AppColors.textSecondaryLight,
      );

  static ThemeData _buildTheme({
    required Brightness brightness,
    required Color background,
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
      onPrimary: AppColors.darkBackground,
      secondary: AppColors.accent,
      onSecondary: AppColors.darkBackground,
      surface: surface,
      onSurface: textPrimary,
      error: AppColors.error,
    );

    final TextTheme textTheme = TextTheme(
      titleLarge: TextStyle(
        fontFamily: fontFamily,
        fontWeight: FontWeight.w600,
        fontSize: 20,
        height: 1.4,
        color: textPrimary,
      ),
      titleMedium: TextStyle(
        fontFamily: fontFamily,
        fontWeight: FontWeight.w600,
        fontSize: 16,
        height: 1.4,
        color: textPrimary,
      ),
      bodyMedium: TextStyle(
        fontFamily: fontFamily,
        fontWeight: FontWeight.w400,
        fontSize: 14,
        height: 1.55,
        color: textPrimary,
      ),
      labelMedium: TextStyle(
        fontFamily: fontFamily,
        fontWeight: FontWeight.w500,
        fontSize: 12,
        height: 1.5,
        color: textSecondary,
      ),
    );

    return ThemeData(
      useMaterial3: true,
      brightness: brightness,
      scaffoldBackgroundColor: background,
      colorScheme: colorScheme,
      fontFamily: fontFamily,
      textTheme: textTheme,
      dividerColor: border,
      splashFactory: NoSplash.splashFactory,
      shadowColor: Colors.transparent,
      cardTheme: CardThemeData(
        color: surface,
        elevation: 0,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AppRadius.large),
          side: BorderSide(color: border, width: 0.5),
        ),
        margin: EdgeInsets.zero,
      ),
      appBarTheme: AppBarTheme(
        backgroundColor: background,
        foregroundColor: textPrimary,
        elevation: 0,
        scrolledUnderElevation: 0,
        surfaceTintColor: Colors.transparent,
      ),
      navigationRailTheme: NavigationRailThemeData(
        backgroundColor: background,
        indicatorColor: AppColors.accentMuted,
        selectedIconTheme: const IconThemeData(color: AppColors.accent),
        unselectedIconTheme: IconThemeData(color: textSecondary),
        selectedLabelTextStyle: TextStyle(
          fontFamily: fontFamily,
          color: textPrimary,
          fontSize: 12,
        ),
        unselectedLabelTextStyle: TextStyle(
          fontFamily: fontFamily,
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
        labelStyle: TextStyle(color: textSecondary, fontFamily: fontFamily),
      ),
      elevatedButtonTheme: ElevatedButtonThemeData(
        style: ElevatedButton.styleFrom(
          backgroundColor: AppColors.accent,
          foregroundColor: AppColors.darkBackground,
          elevation: 0,
          shadowColor: Colors.transparent,
          shape: const RoundedRectangleBorder(
            borderRadius: BorderRadius.all(Radius.circular(AppRadius.small)),
          ),
          textStyle: const TextStyle(fontFamily: fontFamily, fontSize: 14, fontWeight: FontWeight.w600),
          padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 12),
        ),
      ),
      textButtonTheme: TextButtonThemeData(
        style: TextButton.styleFrom(
          foregroundColor: textPrimary,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(AppRadius.small),
          ),
        ),
      ),
      outlinedButtonTheme: OutlinedButtonThemeData(
        style: OutlinedButton.styleFrom(
          foregroundColor: textPrimary,
          side: BorderSide(color: border, width: 0.5),
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(AppRadius.small),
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
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(999),
        ),
      ),
      snackBarTheme: SnackBarThemeData(
        backgroundColor: surface,
        contentTextStyle: TextStyle(color: textPrimary, fontFamily: fontFamily),
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AppRadius.small),
          side: BorderSide(color: border, width: 0.5),
        ),
        behavior: SnackBarBehavior.floating,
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
    final BorderRadius br = BorderRadius.circular(radius);
    final Widget box = DecoratedBox(
      decoration: BoxDecoration(
        borderRadius: br,
        border: Border.all(color: AppColors.glassBorderDark, width: 1),
        color: glass ? null : AppColors.darkSurface,
        gradient: glass
            ? const LinearGradient(
                begin: Alignment.topLeft,
                end: Alignment.bottomRight,
                colors: <Color>[Color(0x14FFFFFF), Color(0x08FFFFFF)],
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
