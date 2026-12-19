import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../theme/app_theme.dart';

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
