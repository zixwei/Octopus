import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/theme/app_theme.dart';

void main() {
  test('AppTheme dark & light enforce Simplified Chinese fallback chain', () {
    for (final ThemeData theme in <ThemeData>[AppTheme.dark, AppTheme.light]) {
      expect(
        AppTheme.fontFamilyFallback.first,
        'Microsoft YaHei UI',
      );
      expect(
        AppTheme.fontFamilyFallback,
        containsAllInOrder(<String>['Microsoft YaHei UI', 'Microsoft YaHei']),
      );
      expect(theme.textTheme.bodyMedium?.fontFamilyFallback,
          AppTheme.fontFamilyFallback);
      expect(theme.textTheme.labelMedium?.fontFamilyFallback,
          AppTheme.fontFamilyFallback);
      expect(theme.textTheme.titleMedium?.fontFamilyFallback,
          AppTheme.fontFamilyFallback);
      expect(theme.chipTheme.labelStyle?.fontFamilyFallback,
          AppTheme.fontFamilyFallback);
      expect(theme.inputDecorationTheme.hintStyle?.fontFamilyFallback,
          AppTheme.fontFamilyFallback);
      expect(theme.snackBarTheme.contentTextStyle?.fontFamilyFallback,
          AppTheme.fontFamilyFallback);
    }
  });
}
