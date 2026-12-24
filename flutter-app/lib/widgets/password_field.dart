import 'package:flutter/material.dart';
import '../core/l10n.dart';

/// 密码/密钥输入框 (#o7kqvu): 默认隐藏, 右侧小眼睛切换显示/隐藏。
/// 全应用密码框统一走这里, 不要再手写 `obscureText: true` 无切换 --
/// 用户填应用专用密码/密钥时看不见自己填了什么, 填错无从核对。
Widget _eyeButton(bool obscure, VoidCallback onPressed) {
  return IconButton(
    tooltip: obscure ? tr('显示') : tr('隐藏'),
    // 图标表示当前状态: 隐藏中闭眼斜杠, 显示中睁眼 (真机反馈反了)。
    icon: Icon(obscure ? Icons.visibility_off : Icons.visibility),
    onPressed: onPressed,
  );
}

class PasswordTextField extends StatefulWidget {
  const PasswordTextField({
    super.key,
    required this.controller,
    required this.labelText,
    this.hintText,
  });

  final TextEditingController controller;
  final String labelText;
  final String? hintText;

  @override
  State<PasswordTextField> createState() => _PasswordTextFieldState();
}

class _PasswordTextFieldState extends State<PasswordTextField> {
  bool _obscure = true;

  @override
  Widget build(BuildContext context) {
    return TextField(
      controller: widget.controller,
      obscureText: _obscure,
      autocorrect: false,
      enableSuggestions: false,
      decoration: InputDecoration(
        labelText: widget.labelText,
        hintText: widget.hintText,
        suffixIcon: _eyeButton(
          _obscure,
          () => setState(() => _obscure = !_obscure),
        ),
      ),
    );
  }
}

/// [PasswordTextField] 的表单版, 给带 validator 的 Form 场景用。
class PasswordTextFormField extends StatefulWidget {
  const PasswordTextFormField({
    super.key,
    required this.controller,
    required this.labelText,
    this.hintText,
    this.validator,
    this.onChanged,
  });

  final TextEditingController controller;
  final String labelText;
  final String? hintText;
  final String? Function(String?)? validator;
  final ValueChanged<String>? onChanged;

  @override
  State<PasswordTextFormField> createState() => _PasswordTextFormFieldState();
}

class _PasswordTextFormFieldState extends State<PasswordTextFormField> {
  bool _obscure = true;

  @override
  Widget build(BuildContext context) {
    return TextFormField(
      controller: widget.controller,
      obscureText: _obscure,
      autocorrect: false,
      enableSuggestions: false,
      decoration: InputDecoration(
        labelText: widget.labelText,
        hintText: widget.hintText,
        suffixIcon: _eyeButton(
          _obscure,
          () => setState(() => _obscure = !_obscure),
        ),
      ),
      validator: widget.validator,
      onChanged: widget.onChanged,
    );
  }
}
