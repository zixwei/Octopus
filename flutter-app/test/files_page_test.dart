import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/errors.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/files_page.dart';

/// 假 Hub 文件接口: 只顶替 /files 四个方法, 记录删除。
class _FakeFilesApiClient extends ApiClient {
  _FakeFilesApiClient() : super(authStore: AuthStore());

  SharedFilesSnapshot snapshot = const SharedFilesSnapshot(
    files: <SharedFile>[
      SharedFile(
        fileId: 'f-1',
        name: '报告.txt',
        contentType: 'text/plain',
        size: 2048,
        sha256: 'ab',
        uploadedByKind: 'agent',
        uploadedByAgentId: 'muse',
      ),
      SharedFile(
        fileId: 'f-2',
        name: 'photo.png',
        contentType: 'image/png',
        size: 1024 * 1024,
        uploadedByKind: 'tenant',
      ),
    ],
    fileCount: 2,
    totalBytes: 2048 + 1024 * 1024,
  );
  Object? listError;
  final List<String> deletedIds = <String>[];

  @override
  Future<SharedFilesSnapshot> listSharedFiles({String? projectId}) async {
    if (listError != null) throw listError!;
    return snapshot;
  }

  @override
  Future<SharedFile> uploadSharedFile({
    required String name,
    required Uint8List bytes,
    required String contentType,
    String? projectId,
  }) async {
    return SharedFile(fileId: 'f-new', name: name, size: bytes.length);
  }

  @override
  Future<Uint8List> downloadSharedFile(String fileId) async {
    return Uint8List.fromList(<int>[1, 2, 3]);
  }

  @override
  Future<void> deleteSharedFile(String fileId) async {
    deletedIds.add(fileId);
    snapshot = SharedFilesSnapshot(
      files: snapshot.files
          .where((SharedFile f) => f.fileId != fileId)
          .toList(),
      fileCount: snapshot.fileCount - 1,
      totalBytes: snapshot.totalBytes,
    );
  }
}

Widget _wrap(_FakeFilesApiClient client) {
  return ProviderScope(
    overrides: <Override>[
      apiClientProvider.overrideWithValue(client),
    ],
    child: const MaterialApp(home: Scaffold(body: FilesPage())),
  );
}

void main() {
  group('模型解析 (Hub GET /files 形状)', () {
    test('列表 + usage + limits', () {
      final SharedFilesSnapshot s = SharedFilesSnapshot.fromJson(
        <String, dynamic>{
          'files': <dynamic>[
            <String, dynamic>{
              'file_id': 'f-1',
              'name': 'a.txt',
              'content_type': 'text/plain',
              'size': 12,
              'sha256': 'cd',
              'uploaded_by_kind': 'agent',
              'uploaded_by_agent_id': 'wuse',
              'created_at': '2026-12-13T01:02:03Z',
            },
          ],
          'usage': <String, dynamic>{'file_count': 1, 'total_bytes': 12},
          'limits': <String, dynamic>{
            'max_file_bytes': 25 * 1024 * 1024,
            'max_tenant_bytes': 500 * 1024 * 1024,
            'max_tenant_files': 1000,
            'allowed_extensions': <dynamic>['txt', 'png'],
          },
        },
      );
      expect(s.files.single.name, 'a.txt');
      expect(s.files.single.uploaderLabel, 'wuse');
      expect(s.fileCount, 1);
      expect(s.maxFileBytes, 25 * 1024 * 1024);
      expect(s.allowedExtensions, <String>['txt', 'png']);
    });

    test('formatFileSize', () {
      expect(formatFileSize(512), '512 B');
      expect(formatFileSize(2048), '2.0 KB');
      expect(formatFileSize(25 * 1024 * 1024), '25.0 MB');
    });
  });

  testWidgets('文件页: 列表 + 上限面板 + 上传入口', (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1280, 900);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(_wrap(_FakeFilesApiClient()));
    await tester.pumpAndSettle();

    expect(find.text('文件'), findsWidgets);
    expect(find.text('报告.txt'), findsOneWidget);
    expect(find.text('photo.png'), findsOneWidget);
    expect(find.textContaining('muse 上传'), findsOneWidget);
    expect(find.textContaining('我 上传'), findsOneWidget);
    expect(find.textContaining('2 / 1000 个文件'), findsOneWidget);
    expect(find.textContaining('单个文件最多 25.0 MB'), findsOneWidget);
    expect(find.text('上传文件'), findsOneWidget);
    expect(find.byIcon(Icons.download_outlined), findsNWidgets(2));
    expect(find.byIcon(Icons.delete_outline), findsNWidgets(2));
  });

  testWidgets('空库显示空状态', (WidgetTester tester) async {
    final _FakeFilesApiClient client = _FakeFilesApiClient()
      ..snapshot = const SharedFilesSnapshot();
    await tester.pumpWidget(_wrap(client));
    await tester.pumpAndSettle();
    expect(find.text('还没有文件'), findsOneWidget);
  });

  testWidgets('老 Hub 404 给升级提示', (WidgetTester tester) async {
    final _FakeFilesApiClient client = _FakeFilesApiClient()
      ..listError = const ApiException(
        statusCode: 404,
        message: '资源不存在, 或不属于当前租户',
      );
    await tester.pumpWidget(_wrap(client));
    await tester.pumpAndSettle();
    expect(find.textContaining('还没有共享文件库'), findsOneWidget);
    expect(find.text('重试'), findsOneWidget);
  });

  testWidgets('删除走确认框, 确认后调接口并刷新', (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1280, 900);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);
    final _FakeFilesApiClient client = _FakeFilesApiClient();
    await tester.pumpWidget(_wrap(client));
    await tester.pumpAndSettle();

    await tester.tap(find.byIcon(Icons.delete_outline).first);
    await tester.pumpAndSettle();
    expect(find.text('删除文件'), findsOneWidget);
    expect(find.textContaining('报告.txt'), findsWidgets);

    await tester.tap(find.text('删除'));
    await tester.pumpAndSettle();
    expect(client.deletedIds, <String>['f-1']);
    expect(find.text('报告.txt'), findsNothing);
    expect(find.text('photo.png'), findsOneWidget);
  });
}
