import 'errors.dart';
import 'login_controller.dart';
import 'models.dart';
import 'app_log.dart';

/// 把登录身份绑到成员订阅 (Hub: POST /agents/{id}/identity)。
///
/// 只处理订阅有效的成员 (subscription_status == valid, 非演示成员); 其余成员
/// 不登录、无订阅, 按 Hub 现有准入规则处理, 这里不碰。尽力而为: 单个成员失败
/// 不影响其他成员, 也不影响登录状态。发给 Hub 的只有 vendor + account_ref_hash。
class IdentityBindingReport {
  int bound = 0;
  int alreadyBound = 0;
  int noSubscription = 0;
  int conflicts = 0;
  int failed = 0;

  /// 成员列表都没拿到 (Hub 未就绪等): 调用方可稍后重试。
  bool listFailed = false;

  /// M-bind: 绑定途中会话/档案已变, 剩余成员不再绑, 调用方
  /// 应清标记在正确的 Hub 上重绑。
  bool aborted = false;
}

typedef ListAgentsFn = Future<List<Agent>> Function();
typedef BindAgentIdentityFn = Future<Map<String, dynamic>> Function(
    String agentId, String vendor, String accountRefHash);

Future<IdentityBindingReport> bindIdentityToMembers(
  LoginIdentity identity, {
  required ListAgentsFn listAgents,
  required BindAgentIdentityFn bind,
  bool Function()? stillCurrent,
}) async {
  final IdentityBindingReport report = IdentityBindingReport();
  final List<Agent> agents;
  try {
    agents = await listAgents();
  } catch (_swE, _swSt) { logSwallowed('identity_binding.dart', _swE, _swSt);
    report.listFailed = true;
    return report;
  }
  for (final Agent agent in agents) {
    // M-bind: 每轮绑定前复查档案仍是当前会话, 切账号后不再把
    // 旧身份绑进新 Hub (凭据 gate 之外的第二道)。
    if (stillCurrent != null && !stillCurrent()) {
      report.aborted = true;
      return report;
    }
    if (agent.isDemo || agent.subscriptionStatus != 'valid') {
      report.noSubscription++;
      continue;
    }
    try {
      final Map<String, dynamic> result =
          await bind(agent.agentId, identity.vendor, identity.accountRefHash);
      if (result['created'] == true) {
        report.bound++;
      } else {
        report.alreadyBound++;
      }
    } on ApiException catch (e) {
      if (e.statusCode == 409 && e.message == 'identity_bound_to_other') {
        report.conflicts++;
      } else if (e.statusCode == 409 && e.message.startsWith('subscription_')) {
        // 列表与绑定之间订阅刚好失效: 按无订阅处理。
        report.noSubscription++;
      } else {
        report.failed++;
      }
    } catch (_swE, _swSt) { logSwallowed('identity_binding.dart', _swE, _swSt);
      report.failed++;
    }
  }
  return report;
}
