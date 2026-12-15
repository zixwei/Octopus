import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/main.dart'
    show
        UpdateService,
        kUpdateAutoRetryAfter,
        kUpdateCheckInterval,
        shouldAutoDownloadUpdate,
        updateInstallerBatch,
        updateManifestUrlAt;

void main() {
  group('版本比较 (数值比, 不是字符串比)', () {
    test('0.1.9 < 0.1.74, 相等与预发布', () {
      expect(UpdateService.compareVersions('0.1.9', '0.1.74'), lessThan(0));
      expect(UpdateService.compareVersions('0.1.74', '0.1.74'), 0);
      expect(UpdateService.compareVersions('0.2.0', '0.1.99'), greaterThan(0));
      expect(UpdateService.compareVersions('0.1.74-beta', '0.1.74'),
          lessThan(0));
      expect(UpdateService.compareVersions('0.1.74+74', '0.1.74'), 0);
    });
  });

  group('自动下载重试门 (#jfkinx)', () {
    final DateTime now = DateTime.utc(2026, 12, 15, 12);
    test('没拉起过/不同版本: 自动下', () {
      expect(
          shouldAutoDownloadUpdate(
              version: '0.1.75',
              launchedVersion: null,
              launchedAt: null,
              now: now),
          isTrue);
      expect(
          shouldAutoDownloadUpdate(
              version: '0.1.75',
              launchedVersion: '0.1.74',
              launchedAt: now,
              now: now),
          isTrue);
    });
    test('同版本刚拉起过: 暂不自动重下 (横条手动重试不受限)', () {
      expect(
          shouldAutoDownloadUpdate(
              version: '0.1.75',
              launchedVersion: '0.1.75',
              launchedAt: now.subtract(const Duration(hours: 1)),
              now: now),
          isFalse);
    });
    test('同版本超过重试间隔: 自动重试, 不永久卡死', () {
      expect(
          shouldAutoDownloadUpdate(
              version: '0.1.75',
              launchedVersion: '0.1.75',
              launchedAt: now.subtract(kUpdateAutoRetryAfter),
              now: now),
          isTrue);
      // 旧数据只有版本没时间: 也重试, 不永久挡。
      expect(
          shouldAutoDownloadUpdate(
              version: '0.1.75',
              launchedVersion: '0.1.75',
              launchedAt: null,
              now: now),
          isTrue);
    });
  });

  test('manifest 地址带时间戳防缓存', () {
    final String url =
        updateManifestUrlAt(DateTime.fromMillisecondsSinceEpoch(12345));
    expect(url, contains('update-manifest.json?t=12345'));
  });

  test('安装器批处理: 先等退出再静默安装, 路径百分号转义', () {
    final String bat =
        updateInstallerBatch(r'C:\Users\a b\Temp\setup-0.1.75.exe');
    expect(bat, contains('ping -n 3'));
    expect(bat.indexOf('ping'), lessThan(bat.indexOf('setup-0.1.75.exe')));
    expect(bat, contains('/VERYSILENT /SUPPRESSMSGBOXES /NORESTART'));
    expect(updateInstallerBatch(r'C:\100%\setup.exe'),
        contains(r'"C:\100%%\setup.exe"'));
  });

  test('复查间隔有界: 长开不重启至多 30 分钟发现新版', () {
    expect(kUpdateCheckInterval, const Duration(minutes: 30));
  });
}
