import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/errors.dart';
import 'package:octopus/core/google_oauth.dart';
import 'package:octopus/core/identity_binding.dart';
import 'package:octopus/core/login_controller.dart';
import 'package:octopus/core/models.dart';

/// 登录状态机单测: OAuth 换成可控的假流程 (模拟回调成功 / 取消 / 失败),
/// 存储换成内存实现。不连 Google, 不碰平台通道。
class FakeFlow implements GoogleSignInFlow {
  FakeFlow({this.configured = true});

  bool configured;
  int signInCalls = 0;
  int cancelCalls = 0;
  Completer<GoogleAccount>? pending;

  @override
  Future<bool> isConfigured() async => configured;

  @override
  Future<GoogleAccount> signIn() {
    signInCalls++;
    pending = Completer<GoogleAccount>();
    return pending!.future;
  }

  @override
  void cancel() {
    cancelCalls++;
    final Completer<GoogleAccount>? p = pending;
    if (p != null && !p.isCompleted) {
      p.completeError(
          const GoogleSignInException(GoogleSignInError.cancelled, '已取消 Google 登录'));
    }
  }

  /// 模拟 loopback 收到授权码并换到 id_token。
  void succeed(
          {String sub = '109876543210987654321',
          String? email = 'xuse@example.com',
          String? pictureUrl}) =>
      pending!.complete(
          GoogleAccount(sub: sub, email: email, pictureUrl: pictureUrl));

  void fail(GoogleSignInException e) => pending!.completeError(e);
}

const String kSub = '109876543210987654321';
final String kHash = sha256.convert(utf8.encode(kSub)).toString();

Future<LoginController> restored(FakeFlow flow, MemoryLoginStorage storage,
    {AvatarFetcher? avatarFetcher}) async {
  final LoginController c = LoginController(
    flow: flow,
    storage: storage,
    clock: () => DateTime.utc(2026, 12, 11, 15),
    // 测试默认不真抓头像 (CDN 不可达), 需要时注入假抓取。
    avatarFetcher: avatarFetcher ?? (_) async => null,
  );
  await c.restore();
  return c;
}

Future<void> signInOk(LoginController c, FakeFlow flow) async {
  final Future<void> f = c.signInWithGoogle();
  expect(c.phase, LoginPhase.signingIn);
  flow.succeed();
  await f;
}

void main() {
  group('helpers', () {
    test('account_ref_hash is SHA-256(sub), 64 lowercase hex', () {
      expect(accountRefHashOf(kSub), kHash);
      expect(RegExp(r'^[0-9a-f]{64}$').hasMatch(kHash), isTrue);
    });

    test('avatar initial and masked email', () {
      expect(avatarInitialOf('xuse@example.com'), 'X');
      expect(avatarInitialOf(null), '?');
      expect(avatarInitialOf(''), '?');
      expect(maskEmail('xuse@example.com'), 'x***@example.com');
      expect(maskEmail('bad'), '');
      expect(maskEmail(null), '');
    });
  });

  group('restore', () {
    test('first launch -> login page', () async {
      final LoginController c = await restored(FakeFlow(), MemoryLoginStorage());
      expect(c.phase, LoginPhase.needsChoice);
      expect(c.showsLoginPage, isTrue);
      expect(c.configured, isTrue);
    });

    test('placeholder config is reported as not configured', () async {
      final LoginController c =
          await restored(FakeFlow(configured: false), MemoryLoginStorage());
      expect(c.configured, isFalse);
      expect(c.showsLoginPage, isTrue);
    });

    test('corrupted record -> login page, no crash', () async {
      final MemoryLoginStorage s = MemoryLoginStorage()
        ..values[LoginController.keyIdentity] = '{not json'
        ..values['other'] = 'x';
      expect((await restored(FakeFlow(), s)).phase, LoginPhase.needsChoice);
      s.values[LoginController.keyIdentity] =
          jsonEncode(<String, dynamic>{'vendor': 'google', 'account_ref_hash': 'short'});
      expect((await restored(FakeFlow(), s)).phase, LoginPhase.needsChoice);
    });

    test('secure storage unavailable -> login page', () async {
      final MemoryLoginStorage s = MemoryLoginStorage()..fail = true;
      expect((await restored(FakeFlow(), s)).phase, LoginPhase.needsChoice);
    });
  });

  group('sign in', () {
    test('success persists hash + initial + masked email only, no token / email / sub', () async {
      final FakeFlow flow = FakeFlow();
      final MemoryLoginStorage s = MemoryLoginStorage();
      final LoginController c = await restored(flow, s);
      final List<LoginPhase> phases = <LoginPhase>[];
      c.addListener(() => phases.add(c.phase));
      await signInOk(c, flow);
      expect(phases, <LoginPhase>[LoginPhase.signingIn, LoginPhase.signedIn]);
      expect(c.isSignedIn, isTrue);
      expect(c.showsLoginPage, isFalse);
      expect(c.identity!.vendor, 'google');
      expect(c.identity!.accountRefHash, kHash);
      expect(c.identity!.avatarInitial, 'X');
      expect(c.identity!.maskedEmail, 'x***@example.com');
      final String stored = s.values[LoginController.keyIdentity]!;
      expect(stored, contains(kHash));
      expect(stored, isNot(contains(kSub)));
      expect(stored, isNot(contains('xuse@example.com')));
      expect(stored.toLowerCase(), isNot(contains('token')));
      // 多账号隔离: 身份按账号分键 + 活跃指针 + 已知清单 + 旧单键双写,
      // 四条记录都不含 sub / 完整邮箱 / token。
      expect(s.values.keys.toSet(), <String>{
        LoginController.keyIdentity,
        LoginController.identityKeyFor(c.activeProfile),
        LoginController.keyActiveProfile,
        LoginController.keyKnownProfiles,
      });
      for (final String value in s.values.values) {
        expect(value, isNot(contains(kSub)));
        expect(value, isNot(contains('xuse@example.com')));
        expect(value.toLowerCase(), isNot(contains('token')));
      }
    });

    test('restart keeps the user signed in without contacting Google', () async {
      final FakeFlow flow = FakeFlow();
      final MemoryLoginStorage s = MemoryLoginStorage();
      await signInOk(await restored(flow, s), flow);
      final FakeFlow flow2 = FakeFlow();
      final LoginController again = await restored(flow2, s);
      expect(again.phase, LoginPhase.signedIn);
      expect(again.identity!.accountRefHash, kHash);
      expect(flow2.signInCalls, 0);
    });

    test('avatar url persists locally, invalid stored url falls back', () async {
      final FakeFlow flow = FakeFlow();
      final MemoryLoginStorage s = MemoryLoginStorage();
      final LoginController c = await restored(flow, s);
      final Future<void> f = c.signInWithGoogle();
      flow.succeed(pictureUrl: 'https://lh3.googleusercontent.com/a/photo=s96-c');
      await f;
      expect(c.identity!.avatarUrl,
          'https://lh3.googleusercontent.com/a/photo=s96-c');
      final LoginController again = await restored(FakeFlow(), s);
      expect(again.identity!.avatarUrl,
          'https://lh3.googleusercontent.com/a/photo=s96-c');
      final Map<String, dynamic> stored =
          jsonDecode(s.values[LoginController.keyIdentity]!) as Map<String, dynamic>;
      stored['avatar_url'] = 'http://evil.example/photo.png';
      s.values[LoginController.keyIdentity] = jsonEncode(stored);
      s.values[LoginController.identityKeyFor(again.activeProfile)] =
          jsonEncode(stored);
      final LoginController third = await restored(FakeFlow(), s);
      expect(third.phase, LoginPhase.signedIn);
      expect(third.identity!.avatarUrl, '');
      expect(third.identity!.avatarInitial, 'X');
    });

    test('avatar bytes are cached locally at sign-in and survive restart',
        () async {
      final Uint8List png = Uint8List.fromList(<int>[137, 80, 78, 71]);
      int fetches = 0;
      final FakeFlow flow = FakeFlow();
      final MemoryLoginStorage s = MemoryLoginStorage();
      final LoginController c = await restored(flow, s,
          avatarFetcher: (String url) async {
        fetches++;
        expect(url, 'https://lh3.googleusercontent.com/a/photo=s96-c');
        return png;
      });
      final Future<void> f = c.signInWithGoogle();
      flow.succeed(pictureUrl: 'https://lh3.googleusercontent.com/a/photo=s96-c');
      await f;
      await Future<void>.delayed(Duration.zero);
      expect(fetches, 1);
      expect(c.identity!.avatarBytes, png);
      final LoginController again = await restored(FakeFlow(), s,
          avatarFetcher: (_) async => throw StateError('must not fetch'));
      expect(again.identity!.avatarBytes, png);
    });

    test('restore backfills local avatar for an old identity; failure is ok',
        () async {
      final MemoryLoginStorage s = MemoryLoginStorage();
      final FakeFlow flow = FakeFlow();
      final LoginController c = await restored(flow, s);
      final Future<void> f = c.signInWithGoogle();
      flow.succeed(pictureUrl: 'https://lh3.googleusercontent.com/a/photo=s96-c');
      await f;
      expect(c.identity!.avatarBytes, isNull);
      final Uint8List png = Uint8List.fromList(<int>[137, 80, 78, 71]);
      final LoginController again =
          await restored(FakeFlow(), s, avatarFetcher: (_) async => png);
      await Future<void>.delayed(Duration.zero);
      expect(again.identity!.avatarBytes, png);
      // 抓不到 (CDN 不可达) 不踢登录, 字母兜底照常。
      final Map<String, dynamic> stored =
          jsonDecode(s.values[LoginController.keyIdentity]!)
              as Map<String, dynamic>;
      stored['avatar_bytes'] = 'not-base64!!';
      s.values[LoginController.keyIdentity] = jsonEncode(stored);
      s.values[LoginController.identityKeyFor(again.activeProfile)] =
          jsonEncode(stored);
      final LoginController third = await restored(FakeFlow(), s);
      await Future<void>.delayed(Duration.zero);
      expect(third.phase, LoginPhase.signedIn);
      expect(third.identity!.avatarBytes, isNull);
      expect(third.identity!.avatarInitial, 'X');
    });

    test('old identity without avatar url: re-login refreshes picture',
        () async {
      final MemoryLoginStorage s = MemoryLoginStorage();
      final FakeFlow flow = FakeFlow();
      final LoginController c = await restored(flow, s);
      // 旧版本登录: id_token 无 picture, 存下身份 avatar_url 为空。
      await signInOk(c, flow);
      expect(c.identity!.avatarUrl, '');
      expect(c.needsAvatarRefresh, isTrue);
      // 重启恢复后仍标记需刷新 (启动补抓无 URL 可抓)。
      final FakeFlow flow2 = FakeFlow();
      final Uint8List png = Uint8List.fromList(<int>[137, 80, 78, 71]);
      final LoginController again =
          await restored(flow2, s, avatarFetcher: (_) async => png);
      expect(again.isSignedIn, isTrue);
      expect(again.needsAvatarRefresh, isTrue);
      // 重新登录拿到 picture 后头像 URL + 本地字节齐, 不再需刷新。
      final Future<void> f = again.signInWithGoogle();
      expect(again.phase, LoginPhase.signingIn);
      flow2.succeed(
          pictureUrl: 'https://lh3.googleusercontent.com/a/photo=s96-c');
      await f;
      await Future<void>.delayed(Duration.zero);
      expect(again.isSignedIn, isTrue);
      expect(again.identity!.avatarUrl,
          'https://lh3.googleusercontent.com/a/photo=s96-c');
      expect(again.identity!.avatarBytes, png);
      expect(again.needsAvatarRefresh, isFalse);
      // 已有头像时不重复登录。
      await again.signInWithGoogle();
      expect(flow2.signInCalls, 1);
    });

    test('avatar refresh cancel keeps signed-in old identity', () async {
      final MemoryLoginStorage s = MemoryLoginStorage();
      final FakeFlow flow = FakeFlow();
      final LoginController c = await restored(flow, s);
      await signInOk(c, flow);
      expect(c.needsAvatarRefresh, isTrue);
      final Future<void> f = c.signInWithGoogle();
      c.cancelSignIn();
      await f;
      expect(c.phase, LoginPhase.signedIn);
      expect(c.identity, isNotNull);
      expect(c.needsAvatarRefresh, isTrue);
    });

    test('cancel while waiting -> back to login page with a notice', () async {
      final FakeFlow flow = FakeFlow();
      final LoginController c = await restored(flow, MemoryLoginStorage());
      final Future<void> f = c.signInWithGoogle();
      c.cancelSignIn();
      await f;
      expect(flow.cancelCalls, 1);
      expect(c.phase, LoginPhase.needsChoice);
      expect(c.message, '已取消 Google 登录');
      expect(c.identity, isNull);
    });

    test('failure -> back to login page with the reason', () async {
      final FakeFlow flow = FakeFlow();
      final LoginController c = await restored(flow, MemoryLoginStorage());
      final Future<void> f = c.signInWithGoogle();
      flow.fail(const GoogleSignInException(GoogleSignInError.timeout, '等待 Google 登录超时, 请重试'));
      await f;
      expect(c.phase, LoginPhase.needsChoice);
      expect(c.message, '等待 Google 登录超时, 请重试');
    });

    test('unexpected error is caught', () async {
      final FakeFlow flow = FakeFlow();
      final LoginController c = await restored(flow, MemoryLoginStorage());
      final Future<void> f = c.signInWithGoogle();
      flow.pending!.completeError(StateError('boom'));
      await f;
      expect(c.phase, LoginPhase.needsChoice);
      expect(c.message, 'Google 登录失败, 请重试');
    });

    test('double tap starts only one sign-in', () async {
      final FakeFlow flow = FakeFlow();
      final LoginController c = await restored(flow, MemoryLoginStorage());
      final Future<void> f1 = c.signInWithGoogle();
      final Future<void> f2 = c.signInWithGoogle();
      flow.succeed();
      await Future.wait(<Future<void>>[f1, f2]);
      expect(flow.signInCalls, 1);
      expect(c.isSignedIn, isTrue);
    });

    test('not configured -> no OAuth started, stays on login page', () async {
      final FakeFlow flow = FakeFlow(configured: false);
      final LoginController c = await restored(flow, MemoryLoginStorage());
      await c.signInWithGoogle();
      expect(flow.signInCalls, 0);
      expect(c.phase, LoginPhase.needsChoice);
      expect(c.message, contains('尚未配置'));
    });

    test('storage write failure: previous session kept, with a notice (F4a)',
        () async {
      final FakeFlow flow = FakeFlow();
      final MemoryLoginStorage s = MemoryLoginStorage();
      final LoginController c = await restored(flow, s);
      s.fail = true;
      await signInOk(c, flow);
      // 保存失败不翻会话: 指针没提交, 内存保留原阶段/原档案,
      // 免得新账号数据写进新目录而重启后回到旧账号成孤儿。
      expect(c.isSignedIn, isFalse);
      expect(c.phase, LoginPhase.needsChoice);
      expect(c.message, contains('保存失败'));
    });

    test('identity hook runs once after sign-in; its failure is swallowed', () async {
      final FakeFlow flow = FakeFlow();
      final LoginController c = await restored(flow, MemoryLoginStorage());
      final List<String> seen = <String>[];
      c.onIdentityReady = (LoginIdentity id) async {
        seen.add(id.accountRefHash);
        throw StateError('hub down');
      };
      await signInOk(c, flow);
      await Future<void>.delayed(Duration.zero);
      expect(seen, <String>[kHash]);
      expect(c.isSignedIn, isTrue);
      await c.syncIdentity();
      expect(seen.length, 2);
    });
  });

  group('skip / sign out', () {
    test('skip -> local mode, remembered across restarts', () async {
      final MemoryLoginStorage s = MemoryLoginStorage();
      final LoginController c = await restored(FakeFlow(), s);
      await c.skip();
      expect(c.phase, LoginPhase.localOnly);
      expect(c.showsLoginPage, isFalse);
      expect(c.identity, isNull);
      expect((await restored(FakeFlow(), s)).phase, LoginPhase.localOnly);
    });

    test('from local mode, settings can reopen the login page and sign in', () async {
      final FakeFlow flow = FakeFlow();
      final MemoryLoginStorage s = MemoryLoginStorage();
      final LoginController c = await restored(flow, s);
      await c.skip();
      await c.openLoginPage();
      expect(c.phase, LoginPhase.needsChoice);
      expect(s.values.containsKey(LoginController.keySkipped), isFalse);
      await signInOk(c, flow);
      expect(c.isSignedIn, isTrue);
    });

    test('sign out clears the local identity and shows the login page', () async {
      final FakeFlow flow = FakeFlow();
      final MemoryLoginStorage s = MemoryLoginStorage();
      final LoginController c = await restored(flow, s);
      await signInOk(c, flow);
      await c.signOut();
      expect(c.phase, LoginPhase.needsChoice);
      expect(c.identity, isNull);
      // 指针写 local 作为退出提交点 (R2), 其余记录全清。
      expect(s.values, <String, String>{
        LoginController.keyActiveProfile: 'local',
      });
      expect((await restored(FakeFlow(), s)).phase, LoginPhase.needsChoice);
    });

    test('hook is not called when signed out', () async {
      final LoginController c = await restored(FakeFlow(), MemoryLoginStorage());
      int calls = 0;
      c.onIdentityReady = (LoginIdentity _) async => calls++;
      await c.syncIdentity();
      expect(calls, 0);
    });
  });

  group('bindIdentityToMembers', () {
    final LoginIdentity identity = LoginIdentity(
      vendor: 'google',
      accountRefHash: kHash,
      avatarInitial: 'X',
      signedInAt: DateTime.utc(2026, 12, 11),
    );

    test('binds only members with a valid subscription, sends hash only', () async {
      final List<List<String>> calls = <List<String>>[];
      final IdentityBindingReport r = await bindIdentityToMembers(
        identity,
        listAgents: () async => const <Agent>[
          Agent(agentId: 'a', subscriptionStatus: 'valid'),
          Agent(agentId: 'b', subscriptionStatus: 'valid'),
          Agent(agentId: 'c', subscriptionStatus: 'missing'),
          Agent(agentId: 'd', subscriptionStatus: 'expired'),
          Agent(agentId: 'demo', subscriptionStatus: 'valid', isDemo: true),
          Agent(agentId: 'e', subscriptionStatus: 'valid'),
          Agent(agentId: 'f', subscriptionStatus: 'valid'),
        ],
        bind: (String agentId, String vendor, String hash) async {
          calls.add(<String>[agentId, vendor, hash]);
          if (agentId == 'b') return <String, dynamic>{'created': false};
          if (agentId == 'e') {
            throw const ApiException(statusCode: 409, message: 'identity_bound_to_other');
          }
          if (agentId == 'f') {
            throw const ApiException(statusCode: 500, message: 'Hub 服务异常, 请稍后重试');
          }
          return <String, dynamic>{'created': true};
        },
      );
      expect(calls.map((List<String> c) => c[0]), <String>['a', 'b', 'e', 'f']);
      expect(calls.every((List<String> c) => c[1] == 'google' && c[2] == kHash), isTrue);
      expect(r.bound, 1);
      expect(r.alreadyBound, 1);
      expect(r.conflicts, 1);
      expect(r.failed, 1);
      expect(r.noSubscription, 3);
      expect(r.listFailed, isFalse);
    });

    test('Hub not reachable -> listFailed, nothing bound', () async {
      final IdentityBindingReport r = await bindIdentityToMembers(
        identity,
        listAgents: () async => throw ApiException.network(),
        bind: (String a, String v, String h) async => <String, dynamic>{'created': true},
      );
      expect(r.listFailed, isTrue);
      expect(r.bound, 0);
    });

    test('M-bind: profile change mid-loop aborts remaining binds', () async {
      final List<String> calls = <String>[];
      int checks = 0;
      final IdentityBindingReport r = await bindIdentityToMembers(
        identity,
        listAgents: () async => const <Agent>[
          Agent(agentId: 'a', subscriptionStatus: 'valid'),
          Agent(agentId: 'b', subscriptionStatus: 'valid'),
          Agent(agentId: 'c', subscriptionStatus: 'valid'),
        ],
        bind: (String agentId, String vendor, String hash) async {
          calls.add(agentId);
          return <String, dynamic>{'created': true};
        },
        stillCurrent: () => ++checks == 1,
      );
      expect(calls, <String>['a']);
      expect(r.bound, 1);
      expect(r.aborted, isTrue);
    });
  });
}
