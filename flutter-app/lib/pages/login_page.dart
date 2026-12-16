import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../core/login_controller.dart';
import '../theme/app_theme.dart';
import '../widgets/app_top_bar.dart';
import '../core/l10n.dart';

/// 首启登录页: Octopus logo、"使用 Google 登录"、"跳过, 先本地使用"。
/// 内嵌 Hub 本地模式不登录也能用; 登录只为身份与订阅绑定。
class LoginPage extends StatelessWidget {
  const LoginPage({super.key, required this.controller});

  final LoginController controller;

  @override
  Widget build(BuildContext context) {
    final TextTheme text = Theme.of(context).textTheme;
    return Scaffold(
      body: Column(
        children: <Widget>[
          AppTopBar(pageTitle: tr('登录')),
          Expanded(
            child: Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 420),
                child: Padding(
                  padding: const EdgeInsets.all(AppSpacing.lg),
                  child: ListenableBuilder(
                    listenable: controller,
                    builder: (BuildContext context, Widget? child) {
                      final bool signingIn = controller.phase == LoginPhase.signingIn;
                      final String? message = controller.message;
                      return Column(
                        mainAxisSize: MainAxisSize.min,
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: <Widget>[
                          Center(
                            child: ClipRRect(
                              borderRadius: BorderRadius.circular(24),
                              child: Image.asset(AppColors.logoAsset(context),
                                  width: 96, height: 96),
                            ),
                          ),
                          const SizedBox(height: AppSpacing.lg),
                          Text(tr('欢迎使用 Octopus'),
                              textAlign: TextAlign.center, style: text.titleLarge),
                          const SizedBox(height: AppSpacing.sm),
                          Text(
                            tr('登录后, 你名下成员的订阅会与 Google 账号绑定。\n') +
                            tr('不登录也可以直接在本机使用。'),
                            textAlign: TextAlign.center,
                            style: text.bodyMedium,
                          ),
                          const SizedBox(height: AppSpacing.x6),
                          if (signingIn) ...<Widget>[
                            Row(
                              mainAxisAlignment: MainAxisAlignment.center,
                              children: <Widget>[
                                SizedBox(
                                  width: 18,
                                  height: 18,
                                  child: CircularProgressIndicator(strokeWidth: 2),
                                ),
                                SizedBox(width: AppSpacing.sm),
                                Flexible(child: Text(tr('已在浏览器中打开 Google 登录页, 完成后回到这里…'))),
                              ],
                            ),
                            const SizedBox(height: AppSpacing.md),
                            OutlinedButton(
                              key: const Key('login-cancel'),
                              onPressed: controller.cancelSignIn,
                              child: Text(tr('取消')),
                            ),
                          ] else ...<Widget>[
                            FilledButton.icon(
                              key: const Key('login-google'),
                              onPressed: controller.configured
                                  ? () => controller.signInWithGoogle()
                                  : null,
                              icon: const _GoogleMark(),
                              label: Text(tr('使用 Google 登录')),
                            ),
                            if (!controller.configured) ...<Widget>[
                              const SizedBox(height: AppSpacing.xs),
                              Text(tr('Google 登录尚未配置, 可先本地使用'),
                                  textAlign: TextAlign.center, style: text.bodySmall),
                            ],
                            const SizedBox(height: AppSpacing.sm),
                            TextButton(
                              key: const Key('login-skip'),
                              onPressed: () => controller.skip(),
                              child: Text(tr('跳过, 先本地使用')),
                            ),
                          ],
                          if (message != null) ...<Widget>[
                            const SizedBox(height: AppSpacing.md),
                            Text(message,
                                textAlign: TextAlign.center,
                                style: text.bodySmall?.copyWith(color: AppColors.error)),
                          ],
                        ],
                      );
                    },
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// 按钮里的 "G" 标记 (纯文字, 不引入额外图片资源)。
class _GoogleMark extends StatelessWidget {
  const _GoogleMark();

  @override
  Widget build(BuildContext context) {
    return Container(
      width: 20,
      height: 20,
      alignment: Alignment.center,
      decoration: const BoxDecoration(color: Colors.white, shape: BoxShape.circle),
      child: const Text('G',
          style: TextStyle(
              color: Color(0xFF4285F4), fontWeight: FontWeight.w700, fontSize: 13)),
    );
  }
}

/// 本地头像: 本地缓存图优先, 其次 Google 头像 URL, 都取不到回退
/// 邮箱首字母; 未登录显示人形图标。
class AccountAvatar extends StatelessWidget {
  const AccountAvatar(
      {super.key, this.initial, this.imageUrl, this.imageBytes, this.radius = 18});

  final String? initial;
  final String? imageUrl;
  final Uint8List? imageBytes;
  final double radius;

  @override
  Widget build(BuildContext context) {
    final String? letter = initial;
    final Widget fallback = CircleAvatar(
      radius: radius,
      backgroundColor: letter == null ? AppColors.glassFill(context) : AppColors.accent,
      foregroundColor: letter == null ? Theme.of(context).colorScheme.onSurface : Colors.white,
      child: letter == null
          ? Icon(Icons.person_outline, size: radius)
          : Text(letter,
              style: TextStyle(fontWeight: FontWeight.w600, fontSize: radius * 0.9)),
    );
    final String url = imageUrl ?? '';
    final Uint8List? bytes = imageBytes;
    if (url.isEmpty && (bytes == null || bytes.isEmpty)) return fallback;
    return SizedBox(
      width: radius * 2,
      height: radius * 2,
      child: Stack(
        fit: StackFit.expand,
        children: <Widget>[
          fallback,
          ClipOval(
            child: bytes != null && bytes.isNotEmpty
                ? Image.memory(
                    bytes,
                    fit: BoxFit.cover,
                    errorBuilder: (_, __, ___) => const SizedBox.shrink(),
                  )
                : Image.network(
                    url,
                    fit: BoxFit.cover,
                    errorBuilder: (_, __, ___) => const SizedBox.shrink(),
                    loadingBuilder:
                        (_, Widget child, ImageChunkEvent? progress) =>
                            progress == null ? child : const SizedBox.shrink(),
                  ),
          ),
        ],
      ),
    );
  }
}
