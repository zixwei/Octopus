import 'package:flutter/material.dart';

import '../core/login_controller.dart';
import '../core/vendor_logos.dart';
import '../theme/app_theme.dart';
import 'account_avatar.dart';

/// 自己消息的头像: Google 登录头像 (本地缓存字节优先, 其次头像 URL),
/// 无头像/未登录回退邮箱首字母或人形图标。加载不阻塞气泡渲染
/// (AccountAvatar 先画占位, 图片到了再盖上)。
class OwnChatAvatar extends StatelessWidget {
  const OwnChatAvatar({super.key, this.size = 32, this.controller});

  final double size;

  /// 测试注入用; 缺省监听全 app 共用的登录控制器, 登录态变化即刷新。
  final LoginController? controller;

  @override
  Widget build(BuildContext context) {
    final LoginController c = controller ?? sharedLoginController;
    return ListenableBuilder(
      listenable: c,
      builder: (BuildContext context, Widget? child) {
        final LoginIdentity? identity = c.identity;
        return AccountAvatar(
          key: const Key('own-chat-avatar'),
          initial: identity?.avatarInitial,
          imageUrl: identity?.avatarUrl,
          imageBytes: identity?.avatarBytes,
          radius: size / 2,
        );
      },
    );
  }
}

/// 聊天气泡行 (Telegram 式, 主人 2026-12-19 定):
/// 自己的消息气泡右侧接 Google 登录头像; 队员回复气泡左侧接该成员
/// 产品的官方 logo (VendorAvatar 走 VENDOR_LOGOS 官方图), 未知产品
/// 回退首字母圆, 绝不挂错 logo。群聊与 1:1 任务气泡共用同一规则。
class ChatBubbleRow extends StatelessWidget {
  const ChatBubbleRow({
    super.key,
    required this.isOwn,
    this.teammateVendor,
    this.teammateName = '',
    this.avatarSize = 32,
    required this.child,
  });

  final bool isOwn;

  /// 队员产品标识 (vendorFor 解析结果); null/未知走首字母回退。
  final String? teammateVendor;
  final String teammateName;
  final double avatarSize;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    if (isOwn) {
      // Row 默认撑满外层 ConstrainedBox 的 maxWidth (560/600), 气泡
      // 只占实际宽度; 不靠 end 对齐时头像贴在气泡右侧、右边留空,
      // 看起来在中间不靠右 (主人 2026-12-20 截图)。end 把气泡+头像
      // 整组顶到行右缘, 头像即贴最右。
      return Row(
        mainAxisAlignment: MainAxisAlignment.end,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Flexible(fit: FlexFit.loose, child: child),
          const SizedBox(width: AppSpacing.sm),
          OwnChatAvatar(size: avatarSize),
        ],
      );
    }
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        VendorAvatar(
          key: const Key('teammate-chat-avatar'),
          vendor: teammateVendor,
          name: teammateName,
          size: avatarSize,
        ),
        const SizedBox(width: AppSpacing.sm),
        Flexible(fit: FlexFit.loose, child: child),
      ],
    );
  }
}
