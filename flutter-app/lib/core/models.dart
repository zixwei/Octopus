import 'dart:convert';

import 'api_client.dart';
import 'errors.dart';
import 'l10n.dart';

DateTime? _parseDateTime(dynamic value) {
  if (value is String && value.isNotEmpty) {
    return DateTime.tryParse(value);
  }
  return null;
}

List<String> _parseStringList(dynamic value) {
  if (value is List) {
    return value.map((dynamic item) => item.toString()).toList();
  }
  if (value is String && value.isNotEmpty) {
    try {
      final dynamic decoded = jsonDecode(value);
      if (decoded is List) {
        return decoded.map((dynamic item) => item.toString()).toList();
      }
    } on FormatException {
      return <String>[];
    }
  }
  return <String>[];
}


/// 产品副标: 有产品就显示 (名字 muse + 产品 Muse 显示 muse · Muse,
/// 与 xuse · Muse 同格式, 不因名字与产品只差大小写而隐藏);
/// 仅当显示名已带 "· 产品" 后缀时才隐藏, 防重复后缀。
String _productLabel(String displayName, String product) {
  final String label = product.trim();
  if (label.isEmpty) return '';
  String norm(String v) => v
      .trim()
      .toLowerCase()
      .replaceAll(RegExp(r'\s*·\s*'), '·')
      .replaceAll(RegExp(r'\s+'), ' ');
  if (norm(displayName).endsWith('·${norm(label)}')) return '';
  return label;
}

/// 注册到 Hub 的 Agent 信息 (GET /agents 行: 见 fleet-kit/app/storage, agents 表)。
class Agent {
  const Agent({
    required this.agentId,
    this.name = '',
    this.endpoint = '',
    this.capabilities = const <String>[],
    this.status = '',
    this.presence = '',
    this.presenceState = '',
    this.leaseExpiresAt,
    this.leaseTaskId = '',
    this.leaseAttemptId = '',
    this.heartbeatStatus = '',
    this.heartbeatAt,
    this.lastSeenAt,
    this.subscriptionStatus = '',
    this.subscriptionExpiresAt,
    this.isDemo = false,
    this.product = '',
    this.role = '',
    this.responseTier = 'realtime',
    this.canDispatch = true,
    this.sortOrder,
    this.createdAt,
    this.disconnectedAt,
    this.nativeHandshakeState = '',
    this.nativeHubCanWake = false,
    this.runtimeLocation = '',
    this.modelName = '',
    this.modelProvider = '',
  });

  final String agentId;
  final String name;

  /// agent 自报的产品名 (如 Muse / Cue), 缺失为空串。
  final String product;

  /// 主人定的职责 (Hub agents.role, 编辑成员时改), 缺失为空串。
  final String role;

  /// 响应等级 (Hub agent_adapters, 主人维护): realtime 实时 /
  /// near_realtime 准实时 (Hub 直调 API) / daily 日询 (网页攒批)。
  /// 缺失按 realtime (有自己进程, 推送唤醒)。
  final String responseTier;

  /// #qsbm6z: 主人开关, 该成员能否派活给其他成员 (Hub can_dispatch,
  /// 默认开; 缺失按开, 与 Hub 默认一致)。
  final bool canDispatch;
  /// 主人拖动排序位 (Hub agents.sort_order, #yta086); null = 未排过,
  /// Hub 按创建时间排在已排序成员之后。列表顺序以 Hub 返回为准。
  final int? sortOrder;
  /// 连接时间 (Hub agents.created_at, 注册/连上时刻); 旧 Hub 或
  /// 解析失败为 null。连接时间排序只认它, 不用 lastSeenAt 冒充。
  final DateTime? createdAt;
  /// #jwwcpv: 主人断开该成员的时间 (Hub disconnected_at); null=未断开
  /// 或已用新连接码连回。
  final DateTime? disconnectedAt;

  bool get isDisconnected => disconnectedAt != null;

  /// 本体握手 (Hub native_handshake.state): verified=产品本体已
  /// OAuth/runner 绑定; pending=本体成员已建但未握手, 不算已连接;
  /// not_native/空=普通成员。旧 Hub 缺失按空。
  final String nativeHandshakeState;

  /// Hub 能否经官方 runner 主动触发该本体 (Codex/Grok/Cursor);
  /// ChatGPT/Grok Bot 为 false, 只能等产品会话自己调用。
  final bool nativeHubCanWake;

  /// 队员自报的运行位置 (Hub agents.runtime_location): 'cloud' =
  /// 云端常驻, 'local' = 本地 agent; 空 = 未上报, 不猜。Octopus
  /// 不支持任何模型, 模型只是队员属性, 由队员心跳自报。
  final String runtimeLocation;

  /// 队员自报的本体模型名/厂商 (Hub agents.model_name /
  /// model_provider); 空 = 未上报。
  final String modelName;
  final String modelProvider;

  String get runtimeLabel => switch (runtimeLocation) {
        'cloud' => tr('云端常驻'),
        'local' => tr('本地'),
        _ => tr('未上报'),
      };

  String get modelLabel {
    if (modelName.isEmpty) return tr('未上报');
    return modelProvider.isEmpty ? modelName : '$modelName · $modelProvider';
  }

  bool get isNativePending => nativeHandshakeState == 'pending';
  bool get isNativeVerified => nativeHandshakeState == 'verified';

  String get responseTierLabel => switch (responseTier) {
        'near_realtime' => tr('准实时'),
        'daily' => tr('日询'),
        _ => tr('实时'),
      };

  /// 显示名: 用户给的名字 (预填或 agent 自报), 没有就用 agent_id。
  String get displayName => name.isEmpty ? agentId : name;

  /// 产品副标: 见 _productLabel。
  String get productLabel => _productLabel(displayName, product);
  final String endpoint;
  final List<String> capabilities;
  final String status;
  final String presence;
  /// Realtime step 1: online / offline / lease_expired (Hub 派生)。
  final String presenceState;
  final DateTime? leaseExpiresAt;
  final String leaseTaskId;
  final String leaseAttemptId;
  /// Hub fleet 心跳状态 (G-35): working/blocked/idle/done/lost, 旧 Hub 缺失为空。
  final String heartbeatStatus;
  final DateTime? heartbeatAt;
  final DateTime? lastSeenAt;
  /// GET /agents 派生字段, 取值以 Hub 为准 (valid / missing / expired / ...), 缺失为空串。
  final String subscriptionStatus;
  /// GET /agents 派生字段 subscription_expires_at, 缺失为 null。
  final DateTime? subscriptionExpiresAt;
  /// GET /agents 派生字段, 缺失为 false; is_demo 成员照常显示。
  final bool isDemo;

  factory Agent.fromJson(Map<String, dynamic> json) {
    final dynamic rawDemo = json['is_demo'];
    return Agent(
      agentId: readString(json, 'agent_id') ?? '',
      name: readString(json, 'name') ?? '',
      endpoint: readString(json, 'endpoint') ?? '',
      capabilities: _parseStringList(json['capabilities']),
      status: readString(json, 'status') ?? '',
      presence: readString(json, 'presence') ?? '',
      presenceState: readString(json, 'presence_state') ?? '',
      leaseExpiresAt: _parseDateTime(json['lease_expires_at']),
      leaseTaskId: readString(json, 'lease_task_id') ?? '',
      leaseAttemptId: readString(json, 'lease_attempt_id') ?? '',
      heartbeatStatus: readString(json, 'heartbeat_status') ?? '',
      heartbeatAt: _parseDateTime(json['heartbeat_at']),
      lastSeenAt: _parseDateTime(json['last_seen_at']),
      subscriptionStatus: readString(json, 'subscription_status') ?? '',
      subscriptionExpiresAt: _parseDateTime(json['subscription_expires_at']),
      isDemo: rawDemo is bool
          ? rawDemo
          : rawDemo is num
              ? rawDemo != 0
              : false,
      product: readString(json, 'product') ?? '',
      role: readString(json, 'role') ?? '',
      responseTier: readString(json, 'response_tier') ?? 'realtime',
      canDispatch: json['can_dispatch'] is bool
          ? json['can_dispatch'] as bool
          : json['can_dispatch'] is num
              ? (json['can_dispatch'] as num) != 0
              : true,
      sortOrder: json['sort_order'] is num
          ? (json['sort_order'] as num).toInt()
          : null,
      createdAt: _parseDateTime(json['created_at']),
      disconnectedAt: _parseDateTime(json['disconnected_at']),
      nativeHandshakeState: json['native_handshake'] is Map
          ? (json['native_handshake']['state']?.toString() ?? '')
          : '',
      nativeHubCanWake: json['native_handshake'] is Map &&
          json['native_handshake']['hub_can_wake'] == true,
      runtimeLocation: readString(json, 'runtime_location') ?? '',
      modelName: readString(json, 'model_name') ?? '',
      modelProvider: readString(json, 'model_provider') ?? '',
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
        'agent_id': agentId,
        'name': name,
        'endpoint': endpoint,
        'capabilities': capabilities,
        'status': status,
        'presence': presence,
        'presence_state': presenceState,
        'lease_expires_at': leaseExpiresAt?.toIso8601String(),
        'lease_task_id': leaseTaskId,
        'lease_attempt_id': leaseAttemptId,
        'heartbeat_status': heartbeatStatus,
        'heartbeat_at': heartbeatAt?.toIso8601String(),
        'last_seen_at': lastSeenAt?.toIso8601String(),
        'subscription_status': subscriptionStatus,
        'subscription_expires_at': subscriptionExpiresAt?.toIso8601String(),
        'is_demo': isDemo,
        'product': product,
        'role': role,
        'response_tier': responseTier,
        'can_dispatch': canDispatch,
        'sort_order': sortOrder,
        'created_at': createdAt?.toIso8601String(),
        'disconnected_at': disconnectedAt?.toIso8601String(),
      };
}


/// 任务账本一条 (GET /tasks/{id}/ledger: 派活->接活->交付->验收/返工
/// + ack/重试/未送达, 一条链按 seq 排序)。
class LedgerEntry {
  const LedgerEntry({
    this.seq = 0,
    this.eventType = '',
    this.actor = '',
    this.recipient = '',
    this.createdAt,
  });

  final int seq;
  final String eventType;
  final String actor;
  final String recipient;
  final DateTime? createdAt;

  String get label {
    switch (eventType) {
      case 'dispatched':
        return tr('派活');
      case 'ack':
        return tr('已确认收到');
      case 'claimed':
        return tr('接活');
      case 'message':
        return tr('消息');
      case 'delivered':
        return tr('交付');
      case 'accepted':
        return tr('验收通过');
      case 'rework':
        return tr('返工');
      case 'handoff':
        return tr('交接');
      case 'lease_expired':
        return tr('租约到期退回');
      case 'delivery_retry':
        return tr('未确认, 重试推送');
      case 'delivery_undelivered':
        return tr('未送达');
      case 'released':
        return tr('释放');
      case 'suspended':
        return tr('暂停');
      case 'resumed':
        return tr('恢复');
      case 'blocked':
        return tr('卡住');
      case 'unblocked':
        return tr('解除卡住');
      case 'escalated':
        return tr('升级处理');
      case 'method_banned':
        return tr('方法禁用');
      case 'action_card':
        return tr('行动卡');
      case 'fleet_event':
        return tr('舰队事件');
      case 'failed':
        return tr('失败');
      case 'cancelled':
        return tr('取消');
      default:
        return eventType;
    }
  }

  factory LedgerEntry.fromJson(Map<String, dynamic> json) {
    final dynamic rawSeq = json['seq'];
    return LedgerEntry(
      seq: rawSeq is num ? rawSeq.toInt() : 0,
      eventType: readString(json, 'event_type') ?? '',
      actor: readString(json, 'actor') ?? '',
      recipient: readString(json, 'recipient') ?? '',
      createdAt: _parseDateTime(json['created_at']),
    );
  }
}


/// 派单时间线读模型 (GET /tasks/{id}/timeline, Buildathon #b9f7g0):
/// 账本链 + ACK + 租约/尝试 + 心跳 + 审计/成本摘要一次返回。
/// 生成草稿: AMD Token Lab DeepSeek-V4-Flash; wuse 复核改定。
/// 派单时间线 (GET /tasks/{id}/timeline)。
class TaskTimeline {
  const TaskTimeline({
    this.taskId = '',
    this.fleetTaskId,
    this.hubTaskId,
    this.entries = const [],
    this.lease = const TimelineLease(),
    this.attempts = const [],
    this.heartbeatCurrent,
    this.heartbeatHistory = const [],
    this.ackSummary = const TimelineAckSummary(),
    this.result = const TimelineResult(),
    this.auditSummary = const TimelineAuditSummary(),
    this.costSummary = const TimelineCostSummary(),
    this.gaps = const [],
  });

  final String taskId;
  final String? fleetTaskId;
  final String? hubTaskId;
  final List<TimelineEntry> entries;
  final TimelineLease lease;
  final List<TimelineAttempt> attempts;
  final TimelineHeartbeat? heartbeatCurrent;
  final List<TimelineHeartbeatBeat> heartbeatHistory;
  final TimelineAckSummary ackSummary;
  final TimelineResult result;
  final TimelineAuditSummary auditSummary;
  final TimelineCostSummary costSummary;
  final List<String> gaps;

  factory TaskTimeline.fromJson(Map<String, dynamic> json) {
    return TaskTimeline(
      taskId: readString(json, 'task_id') ?? '',
      fleetTaskId: readString(json, 'fleet_task_id'),
      hubTaskId: readString(json, 'hub_task_id'),
      entries: (json['entries'] is List)
          ? (json['entries'] as List)
              .map((dynamic item) => TimelineEntry.fromJson(asJsonMap(item)))
              .toList()
          : const [],
      lease: json['lease'] is Map
          ? TimelineLease.fromJson(asJsonMap(json['lease']))
          : const TimelineLease(),
      attempts: (json['attempts'] is List)
          ? (json['attempts'] as List)
              .map((dynamic item) => TimelineAttempt.fromJson(asJsonMap(item)))
              .toList()
          : const [],
      heartbeatCurrent: json['heartbeat_current'] is Map
          ? TimelineHeartbeat.fromJson(asJsonMap(json['heartbeat_current']))
          : null,
      heartbeatHistory: (json['heartbeat_history'] is List)
          ? (json['heartbeat_history'] as List)
              .map((dynamic item) =>
                  TimelineHeartbeatBeat.fromJson(asJsonMap(item)))
              .toList()
          : const [],
      ackSummary: json['ack_summary'] is Map
          ? TimelineAckSummary.fromJson(asJsonMap(json['ack_summary']))
          : const TimelineAckSummary(),
      result: json['result'] is Map
          ? TimelineResult.fromJson(asJsonMap(json['result']))
          : const TimelineResult(),
      auditSummary: json['audit_summary'] is Map
          ? TimelineAuditSummary.fromJson(asJsonMap(json['audit_summary']))
          : const TimelineAuditSummary(),
      costSummary: json['cost_summary'] is Map
          ? TimelineCostSummary.fromJson(asJsonMap(json['cost_summary']))
          : const TimelineCostSummary(),
      gaps: _parseStringList(json['gaps']),
    );
  }
}

/// 时间线条目。
class TimelineEntry {
  const TimelineEntry({
    this.seq = 0,
    this.at,
    this.eventType = '',
    this.category = '',
    this.label = '',
    this.actor = '',
    this.recipient = '',
    this.detail = const {},
  });

  final int seq;
  final DateTime? at;
  final String eventType;
  final String category;
  final String label;
  final String actor;
  final String recipient;
  final Map<String, dynamic> detail;

  /// 从 detail 中提取关键字段生成简短摘要。
  String get detailSummary {
    const keys = [
      'slug',
      'summary',
      'query',
      'reason',
      'risk',
      'title',
      'verb',
      'note',
      'output_ref',
      'progress',
    ];
    final parts = <String>[];
    for (final key in keys) {
      final value = detail[key];
      if (value is String && value.isNotEmpty) {
        parts.add(value);
      }
    }
    return parts.join(' · ');
  }

  factory TimelineEntry.fromJson(Map<String, dynamic> json) {
    return TimelineEntry(
      seq: (json['seq'] is num) ? (json['seq'] as num).toInt() : 0,
      at: _parseDateTime(json['at']),
      eventType: readString(json, 'event_type') ?? '',
      category: readString(json, 'category') ?? '',
      label: readString(json, 'label') ?? '',
      actor: readString(json, 'actor') ?? '',
      recipient: readString(json, 'recipient') ?? '',
      detail: asJsonMap(json['detail']),
    );
  }
}

/// 租约信息。
class TimelineLease {
  const TimelineLease({
    this.holder,
    this.currentAttempt,
    this.leaseExpires,
    this.leaseMinutes,
    this.leaseState = 'none',
    this.secondsRemaining,
  });

  final String? holder;
  final String? currentAttempt;
  final DateTime? leaseExpires;
  final int? leaseMinutes;
  final String leaseState;
  final double? secondsRemaining;

  factory TimelineLease.fromJson(Map<String, dynamic> json) {
    return TimelineLease(
      holder: readString(json, 'holder'),
      currentAttempt: readString(json, 'current_attempt'),
      leaseExpires: _parseDateTime(json['lease_expires']),
      leaseMinutes: (json['lease_minutes'] is num)
          ? (json['lease_minutes'] as num).toInt()
          : null,
      leaseState: readString(json, 'lease_state') ?? 'none',
      secondsRemaining: (json['seconds_remaining'] is num)
          ? (json['seconds_remaining'] as num).toDouble()
          : null,
    );
  }
}

/// 尝试记录。
class TimelineAttempt {
  const TimelineAttempt({
    this.attemptId = '',
    this.role = '',
    this.status = '',
    this.startedAt,
    this.endedAt,
    this.note = '',
  });

  final String attemptId;
  final String role;
  final String status;
  final DateTime? startedAt;
  final DateTime? endedAt;
  final String note;

  factory TimelineAttempt.fromJson(Map<String, dynamic> json) {
    return TimelineAttempt(
      attemptId: readString(json, 'attempt_id') ?? '',
      role: readString(json, 'role') ?? '',
      status: readString(json, 'status') ?? '',
      startedAt: _parseDateTime(json['started_at']),
      endedAt: _parseDateTime(json['ended_at']),
      note: readString(json, 'note') ?? '',
    );
  }
}

/// 心跳信息。
class TimelineHeartbeat {
  const TimelineHeartbeat({
    this.role = '',
    this.status = '',
    this.attemptId = '',
    this.at,
    this.leaseExpires,
    this.progress = '',
    this.overdue = false,
    this.leaseExpired = false,
    this.presenceState = '',
  });

  final String role;
  final String status;
  final String attemptId;
  final DateTime? at;
  final DateTime? leaseExpires;
  final String progress;
  final bool overdue;
  final bool leaseExpired;
  final String presenceState;

  factory TimelineHeartbeat.fromJson(Map<String, dynamic> json) {
    return TimelineHeartbeat(
      role: readString(json, 'role') ?? '',
      status: readString(json, 'status') ?? '',
      attemptId: readString(json, 'attempt_id') ?? '',
      at: _parseDateTime(json['at']),
      leaseExpires: _parseDateTime(json['lease_expires']),
      progress: readString(json, 'progress') ?? '',
      overdue: json['overdue'] == true,
      leaseExpired: json['lease_expired'] == true,
      presenceState: readString(json, 'presence_state') ?? '',
    );
  }
}

/// 心跳历史一拍 (fleet_heartbeat_history 一行, #b9f7g0 尝试 2)。
/// 生成草稿: AMD Token Lab DeepSeek-V4.1-Flash; wuse 复核改定。
class TimelineHeartbeatBeat {
  const TimelineHeartbeatBeat({
    this.seq = 0,
    this.at,
    this.role = '',
    this.status = '',
    this.statusLabel = '',
    this.attemptId,
    this.taskId,
    this.leaseExpires,
    this.progress = '',
  });

  final int seq;
  final DateTime? at;
  final String role;
  final String status;
  final String statusLabel;
  final String? attemptId;
  final String? taskId;
  final DateTime? leaseExpires;
  final String progress;

  /// 状态 + 一句话进度, 如 "工作中 · halfway"。
  String get summary {
    final String label = statusLabel.isNotEmpty ? statusLabel : status;
    if (progress.isEmpty) return label;
    return '$label · $progress';
  }

  factory TimelineHeartbeatBeat.fromJson(Map<String, dynamic> json) {
    return TimelineHeartbeatBeat(
      seq: (json['seq'] is num) ? (json['seq'] as num).toInt() : 0,
      at: _parseDateTime(json['at']),
      role: readString(json, 'role') ?? '',
      status: readString(json, 'status') ?? '',
      statusLabel: readString(json, 'status_label') ?? '',
      attemptId: readString(json, 'attempt_id'),
      taskId: readString(json, 'task_id'),
      leaseExpires: _parseDateTime(json['lease_expires']),
      progress: readString(json, 'progress') ?? '',
    );
  }
}

/// 确认汇总。
class TimelineAckSummary {
  const TimelineAckSummary({
    this.total = 0,
    this.acked = 0,
    this.pending = 0,
    this.undelivered = 0,
    this.firstAckLatencySeconds,
    this.deliveries = const [],
  });

  final int total;
  final int acked;
  final int pending;
  final int undelivered;
  final double? firstAckLatencySeconds;
  final List<TimelineDelivery> deliveries;

  factory TimelineAckSummary.fromJson(Map<String, dynamic> json) {
    return TimelineAckSummary(
      total: (json['total'] is num) ? (json['total'] as num).toInt() : 0,
      acked: (json['acked'] is num) ? (json['acked'] as num).toInt() : 0,
      pending: (json['pending'] is num) ? (json['pending'] as num).toInt() : 0,
      undelivered: (json['undelivered'] is num)
          ? (json['undelivered'] as num).toInt()
          : 0,
      firstAckLatencySeconds: (json['first_ack_latency_seconds'] is num)
          ? (json['first_ack_latency_seconds'] as num).toDouble()
          : null,
      deliveries: (json['deliveries'] is List)
          ? (json['deliveries'] as List)
              .map((dynamic item) => TimelineDelivery.fromJson(asJsonMap(item)))
              .toList()
          : const [],
    );
  }
}

/// 投递记录。
class TimelineDelivery {
  const TimelineDelivery({
    this.deliveryId = '',
    this.kind = '',
    this.recipientAgentId = '',
    this.level = '',
    this.status = '',
    this.attempts = 0,
    this.maxAttempts = 0,
    this.nextRetryAt,
    this.ackedAt,
    this.terminal = '',
  });

  final String deliveryId;
  final String kind;
  final String recipientAgentId;
  final String level;
  final String status;
  final int attempts;
  final int maxAttempts;
  final DateTime? nextRetryAt;
  final DateTime? ackedAt;

  /// ACK 终态 (审计页下发 acked/undelivered/pending; 时间线不下发时
  /// 按 status/ackedAt 推导, 与 Hub delivery_terminal 同口径)。
  final String terminal;

  String get terminalState {
    if (terminal.isNotEmpty) return terminal;
    if (status == 'acked' || ackedAt != null) return 'acked';
    if (status == 'undelivered' || status == 'failed' ||
        status == 'exhausted') {
      return 'undelivered';
    }
    return 'pending';
  }

  String get terminalLabel {
    switch (terminalState) {
      case 'acked':
        return tr('已确认');
      case 'undelivered':
        return tr('未送达');
      default:
        return tr('待确认');
    }
  }

  factory TimelineDelivery.fromJson(Map<String, dynamic> json) {
    return TimelineDelivery(
      deliveryId: readString(json, 'delivery_id') ?? '',
      kind: readString(json, 'kind') ?? '',
      recipientAgentId: readString(json, 'recipient_agent_id') ?? '',
      level: readString(json, 'level') ?? '',
      status: readString(json, 'status') ?? '',
      attempts: (json['attempts'] is num)
          ? (json['attempts'] as num).toInt()
          : 0,
      maxAttempts: (json['max_attempts'] is num)
          ? (json['max_attempts'] as num).toInt()
          : 0,
      nextRetryAt: _parseDateTime(json['next_retry_at']),
      ackedAt: _parseDateTime(json['acked_at']),
      terminal: readString(json, 'terminal') ?? '',
    );
  }
}

/// 结果信息。
class TimelineResult {
  const TimelineResult({
    this.eventType,
    this.label,
    this.at,
    this.actor,
    this.detail = const {},
    this.status,
    this.statusLabel,
    this.snapshot,
  });

  final String? eventType;
  final String? label;
  final DateTime? at;
  final String? actor;
  final Map<String, dynamic> detail;
  final String? status;
  final String? statusLabel;
  final TimelineSnapshot? snapshot;

  factory TimelineResult.fromJson(Map<String, dynamic> json) {
    return TimelineResult(
      eventType: readString(json, 'event_type'),
      label: readString(json, 'label'),
      at: _parseDateTime(json['at']),
      actor: readString(json, 'actor'),
      detail: asJsonMap(json['detail']),
      status: readString(json, 'status'),
      statusLabel: readString(json, 'status_label'),
      snapshot: json['snapshot'] is Map
          ? TimelineSnapshot.fromJson(asJsonMap(json['snapshot']))
          : null,
    );
  }
}

/// 快照信息。
class TimelineSnapshot {
  const TimelineSnapshot({
    this.goal = '',
    this.done = const [],
    this.blocker = '',
    this.nextSteps = const [],
    this.updatedAt,
    this.updatedBy = '',
  });

  final String goal;
  final List<String> done;
  final String blocker;
  final List<String> nextSteps;
  final DateTime? updatedAt;
  final String updatedBy;

  factory TimelineSnapshot.fromJson(Map<String, dynamic> json) {
    return TimelineSnapshot(
      goal: readString(json, 'goal') ?? '',
      done: _parseStringList(json['done']),
      blocker: readString(json, 'blocker') ?? '',
      nextSteps: _parseStringList(json['next_steps']),
      updatedAt: _parseDateTime(json['updated_at']),
      updatedBy: readString(json, 'updated_by') ?? '',
    );
  }
}

/// 审计汇总。
class TimelineAuditSummary {
  const TimelineAuditSummary({
    this.count = 0,
    this.latestSeq,
    this.latestAt,
    this.latestHash,
    this.actions = const [],
    this.entries = const [],
  });

  final int count;
  final int? latestSeq;
  final DateTime? latestAt;
  final String? latestHash;
  final List<String> actions;
  final List<TimelineAuditEntry> entries;

  factory TimelineAuditSummary.fromJson(Map<String, dynamic> json) {
    return TimelineAuditSummary(
      count: (json['count'] is num) ? (json['count'] as num).toInt() : 0,
      latestSeq: (json['latest_seq'] is num)
          ? (json['latest_seq'] as num).toInt()
          : null,
      latestAt: _parseDateTime(json['latest_at']),
      latestHash: readString(json, 'latest_hash'),
      actions: _parseStringList(json['actions']),
      entries: (json['entries'] is List)
          ? (json['entries'] as List)
              .map((dynamic item) => TimelineAuditEntry.fromJson(asJsonMap(item)))
              .toList()
          : const [],
    );
  }
}

/// 审计条目。
class TimelineAuditEntry {
  const TimelineAuditEntry({
    this.seq = 0,
    this.action = '',
    this.target = '',
    this.at,
    this.principal = const {},
    this.hashOk,
  });

  final int seq;
  final String action;
  final String target;
  final DateTime? at;
  final Map<String, dynamic> principal;

  /// 本条哈希复算是否对得上 (审计页下发; 时间线摘要不下发时为 null)。
  final bool? hashOk;

  factory TimelineAuditEntry.fromJson(Map<String, dynamic> json) {
    return TimelineAuditEntry(
      seq: (json['seq'] is num) ? (json['seq'] as num).toInt() : 0,
      action: readString(json, 'action') ?? '',
      target: readString(json, 'target') ?? '',
      at: _parseDateTime(json['at']),
      principal: asJsonMap(json['principal']),
      hashOk: json['hash_ok'] is bool ? json['hash_ok'] as bool : null,
    );
  }
}

/// 成本汇总。
class TimelineCostSummary {
  const TimelineCostSummary({
    this.totalCents = 0,
    this.byTier = const {},
    this.count = 0,
  });

  final int totalCents;
  final Map<String, int> byTier;
  final int count;

  /// 格式化总金额为美元字符串，如 $2.00。
  String get totalLabel {
    final dollars = totalCents / 100;
    return '\$${dollars.toStringAsFixed(2)}';
  }

  factory TimelineCostSummary.fromJson(Map<String, dynamic> json) {
    final byTierRaw = asJsonMap(json['by_tier']);
    final byTier = <String, int>{};
    byTierRaw.forEach((key, value) {
      if (value is num) {
        byTier[key] = value.toInt();
      }
    });
    return TimelineCostSummary(
      totalCents: (json['total_cents'] is num)
          ? (json['total_cents'] as num).toInt()
          : 0,
      byTier: byTier,
      count: (json['count'] is num) ? (json['count'] as num).toInt() : 0,
    );
  }
}

/// 结果 + 审计页读模型 (GET /tasks/{id}/audit-page, Buildathon
/// #b9f7g0 attempt 4): 结果事件 + 投递结果 + 审计链状态 + 成本三档。
/// 自报成本恒未核 (verified=false), 页面明示, 不与实测合并。
class TaskAuditPage {
  const TaskAuditPage({
    this.taskId = '',
    this.fleetTaskId,
    this.chain = const AuditChainStatus(),
    this.results = const [],
    this.statusLabel,
    this.snapshotDone = const [],
    this.snapshotNextSteps = const [],
    this.attempts = const [],
    this.deliveries = const AuditDeliveries(),
    this.auditEntries = const [],
    this.costs = const AuditCosts(),
    this.events = const [],
    this.routerEvents = const [],
    this.nexus = const NexusProofStatus(),
    this.gaps = const [],
    this.exportText = '',
  });

  final String taskId;
  final String? fleetTaskId;
  final AuditChainStatus chain;
  final List<AuditResultEntry> results;
  final String? statusLabel;
  final List<String> snapshotDone;
  final List<String> snapshotNextSteps;
  final List<TimelineAttempt> attempts;
  final AuditDeliveries deliveries;
  final List<TimelineAuditEntry> auditEntries;
  final AuditCosts costs;
  final List<TimelineEntry> events;
  final List<TimelineEntry> routerEvents;
  final NexusProofStatus nexus;
  final List<String> gaps;
  final String exportText;

  factory TaskAuditPage.fromJson(Map<String, dynamic> json) {
    final Map<String, dynamic> resultStatus = asJsonMap(json['result_status']);
    final Map<String, dynamic> snapshot = asJsonMap(resultStatus['snapshot']);
    return TaskAuditPage(
      taskId: readString(json, 'task_id') ?? '',
      fleetTaskId: readString(json, 'fleet_task_id'),
      chain: json['chain'] is Map
          ? AuditChainStatus.fromJson(asJsonMap(json['chain']))
          : const AuditChainStatus(),
      results: (json['results'] is List)
          ? (json['results'] as List)
              .map((dynamic item) =>
                  AuditResultEntry.fromJson(asJsonMap(item)))
              .toList()
          : const [],
      statusLabel: readString(resultStatus, 'status_label') ??
          readString(resultStatus, 'status'),
      snapshotDone: _parseStringList(snapshot['done']),
      snapshotNextSteps: _parseStringList(snapshot['next_steps']),
      attempts: (json['attempts'] is List)
          ? (json['attempts'] as List)
              .map((dynamic item) =>
                  TimelineAttempt.fromJson(asJsonMap(item)))
              .toList()
          : const [],
      deliveries: json['deliveries'] is Map
          ? AuditDeliveries.fromJson(asJsonMap(json['deliveries']))
          : const AuditDeliveries(),
      auditEntries: (json['audit_entries'] is List)
          ? (json['audit_entries'] as List)
              .map((dynamic item) =>
                  TimelineAuditEntry.fromJson(asJsonMap(item)))
              .toList()
          : const [],
      costs: json['costs'] is Map
          ? AuditCosts.fromJson(asJsonMap(json['costs']))
          : const AuditCosts(),
      events: (json['events'] is List)
          ? (json['events'] as List)
              .map((dynamic item) => TimelineEntry.fromJson(asJsonMap(item)))
              .toList()
          : const [],
      routerEvents: (json['router_events'] is List)
          ? (json['router_events'] as List)
              .map((dynamic item) => TimelineEntry.fromJson(asJsonMap(item)))
              .toList()
          : const [],
      nexus: json['nexus'] is Map
          ? NexusProofStatus.fromJson(asJsonMap(json['nexus']))
          : const NexusProofStatus(),
      gaps: _parseStringList(json['gaps']),
      exportText: readString(json, 'export_text') ?? '',
    );
  }
}

/// Nexus 证明状态 (GET /nexus/status 与审计页 nexus 区同形)。
/// 密钥与地址永不下发, 这里只有开关与证明留存状态。
class NexusProofStatus {
  const NexusProofStatus({
    this.enabled = false,
    this.configured = false,
    this.proofRecorded = false,
    this.proofAt,
    this.proofHash,
    this.proofSource,
    this.proofSourceAgent,
    this.proofRegisteredAt,
  });

  final bool enabled;
  final bool configured;
  final bool proofRecorded;
  final DateTime? proofAt;
  final String? proofHash;

  /// #fnhoki: registered (agent 登记) / file (本地证明文件); 登记来源
  /// agent 与登记时间, 文件方式为 null。
  final String? proofSource;
  final String? proofSourceAgent;
  final DateTime? proofRegisteredAt;

  String get statusLabel {
    if (proofRecorded) return tr('证明已留存');
    if (configured) return tr('已配置, 待跑证明');
    if (enabled) return tr('已启用未配置');
    return tr('未配置 (coupon 待到)');
  }

  String get proofHashShort {
    final String? h = proofHash;
    if (h == null || h.isEmpty) return '-';
    return h.length > 12 ? h.substring(0, 12) : h;
  }

  factory NexusProofStatus.fromJson(Map<String, dynamic> json) {
    return NexusProofStatus(
      enabled: json['enabled'] == true,
      configured: json['configured'] == true,
      proofRecorded: json['proof_recorded'] == true,
      proofAt: _parseDateTime(json['proof_at']),
      proofHash: readString(json, 'proof_hash'),
      proofSource: readString(json, 'proof_source'),
      proofSourceAgent: readString(json, 'proof_source_agent'),
      proofRegisteredAt: _parseDateTime(json['proof_registered_at']),
    );
  }
}

/// 审计链状态。ok 为 null 表示本轮没有校验结论 (不猜);
/// scope: tenant_chain (全链校验, 主人) / task_entries (本任务条目复算, 成员)。
class AuditChainStatus {
  const AuditChainStatus({
    this.ok,
    this.scope = '',
    this.taskEntryCount = 0,
    this.latestSeq,
    this.latestAt,
    this.latestHash,
    this.brokenAtSeq,
    this.entriesHashOk = false,
  });

  final bool? ok;
  final String scope;
  final int taskEntryCount;
  final int? latestSeq;
  final DateTime? latestAt;
  final String? latestHash;
  final int? brokenAtSeq;

  /// 本任务全部审计条目哈希复算是否全对 (无条目时为 false)。
  final bool entriesHashOk;

  String get statusLabel {
    if (ok == true) return tr('审计链完整');
    if (ok == false) {
      return brokenAtSeq == null ? tr('审计链已断') : trf('审计链已断 (seq {0})', <Object?>[brokenAtSeq]);
    }
    return tr('审计链未校验');
  }

  String get scopeLabel =>
      scope == 'task_entries' ? tr('本任务条目复算') : tr('全链校验');

  factory AuditChainStatus.fromJson(Map<String, dynamic> json) {
    return AuditChainStatus(
      ok: json['ok'] is bool ? json['ok'] as bool : null,
      scope: readString(json, 'scope') ?? '',
      taskEntryCount: (json['task_entry_count'] is num)
          ? (json['task_entry_count'] as num).toInt()
          : 0,
      latestSeq: (json['latest_seq'] is num)
          ? (json['latest_seq'] as num).toInt()
          : null,
      latestAt: _parseDateTime(json['latest_at']),
      latestHash: readString(json, 'latest_hash'),
      brokenAtSeq: (json['broken_at_seq'] is num)
          ? (json['broken_at_seq'] as num).toInt()
          : null,
      entriesHashOk: json['entries_hash_ok'] == true,
    );
  }
}

/// 结果事件 (交付/验收/返工/失败/取消)。
class AuditResultEntry {
  const AuditResultEntry({
    this.seq = 0,
    this.at,
    this.eventType = '',
    this.label = '',
    this.actor = '',
    this.recipient = '',
    this.detail = const {},
  });

  final int seq;
  final DateTime? at;
  final String eventType;
  final String label;
  final String actor;
  final String recipient;
  final Map<String, dynamic> detail;

  String get detailSummary {
    const keys = ['output_ref', 'note', 'summary', 'reason', 'title'];
    final parts = <String>[];
    for (final key in keys) {
      final value = detail[key];
      if (value is String && value.isNotEmpty) {
        parts.add(value);
      }
    }
    return parts.join(' · ');
  }

  factory AuditResultEntry.fromJson(Map<String, dynamic> json) {
    return AuditResultEntry(
      seq: (json['seq'] is num) ? (json['seq'] as num).toInt() : 0,
      at: _parseDateTime(json['at']),
      eventType: readString(json, 'event_type') ?? '',
      label: readString(json, 'label') ?? '',
      actor: readString(json, 'actor') ?? '',
      recipient: readString(json, 'recipient') ?? '',
      detail: asJsonMap(json['detail']),
    );
  }
}

/// 投递结果汇总 (ACK 状态)。
class AuditDeliveries {
  const AuditDeliveries({
    this.total = 0,
    this.acked = 0,
    this.pending = 0,
    this.undelivered = 0,
    this.items = const [],
  });

  final int total;
  final int acked;
  final int pending;
  final int undelivered;
  final List<TimelineDelivery> items;

  factory AuditDeliveries.fromJson(Map<String, dynamic> json) {
    return AuditDeliveries(
      total: (json['total'] is num) ? (json['total'] as num).toInt() : 0,
      acked: (json['acked'] is num) ? (json['acked'] as num).toInt() : 0,
      pending:
          (json['pending'] is num) ? (json['pending'] as num).toInt() : 0,
      undelivered: (json['undelivered'] is num)
          ? (json['undelivered'] as num).toInt()
          : 0,
      items: (json['items'] is List)
          ? (json['items'] as List)
              .map((dynamic item) =>
                  TimelineDelivery.fromJson(asJsonMap(item)))
              .toList()
          : const [],
    );
  }
}

/// 成本三档汇总。self_reported 恒未核。
class AuditCosts {
  const AuditCosts({
    this.totalCents = 0,
    this.count = 0,
    this.tiers = const [],
    this.entries = const [],
  });

  final int totalCents;
  final int count;
  final List<AuditCostTier> tiers;
  final List<AuditCostEntry> entries;

  String get totalLabel {
    final dollars = totalCents / 100;
    return '\$${dollars.toStringAsFixed(2)}';
  }

  factory AuditCosts.fromJson(Map<String, dynamic> json) {
    return AuditCosts(
      totalCents: (json['total_cents'] is num)
          ? (json['total_cents'] as num).toInt()
          : 0,
      count: (json['count'] is num) ? (json['count'] as num).toInt() : 0,
      tiers: (json['tiers'] is List)
          ? (json['tiers'] as List)
              .map((dynamic item) => AuditCostTier.fromJson(asJsonMap(item)))
              .toList()
          : const [],
      entries: (json['entries'] is List)
          ? (json['entries'] as List)
              .map((dynamic item) =>
                  AuditCostEntry.fromJson(asJsonMap(item)))
              .toList()
          : const [],
    );
  }
}

/// 成本档位 (hub_measured 已核 / self_reported 未核 / subscription 固定)。
class AuditCostTier {
  const AuditCostTier({
    this.tier = '',
    this.totalCents = 0,
    this.count = 0,
    this.verified = false,
  });

  final String tier;
  final int totalCents;
  final int count;
  final bool verified;

  String get label {
    switch (tier) {
      case 'hub_measured':
        return tr('Hub 实测 (已核)');
      case 'self_reported':
        return tr('成员自报 (未核)');
      case 'subscription':
        return tr('订阅固定成本');
      default:
        return tier;
    }
  }

  String get totalLabel {
    final dollars = totalCents / 100;
    return '\$${dollars.toStringAsFixed(2)}';
  }

  factory AuditCostTier.fromJson(Map<String, dynamic> json) {
    return AuditCostTier(
      tier: readString(json, 'tier') ?? '',
      totalCents: (json['total_cents'] is num)
          ? (json['total_cents'] as num).toInt()
          : 0,
      count: (json['count'] is num) ? (json['count'] as num).toInt() : 0,
      verified: json['verified'] == true,
    );
  }
}

/// 成本条目 (不含备注)。
class AuditCostEntry {
  const AuditCostEntry({
    this.entryId = '',
    this.agentId,
    this.tier = '',
    this.verified = false,
    this.amountCents = 0,
    this.tokensIn,
    this.tokensOut,
    this.model = '',
    this.createdAt,
  });

  final String entryId;
  final String? agentId;
  final String tier;
  final bool verified;
  final int amountCents;
  final int? tokensIn;
  final int? tokensOut;
  final String model;
  final DateTime? createdAt;

  String get amountLabel {
    final dollars = amountCents / 100;
    return '\$${dollars.toStringAsFixed(2)}';
  }

  factory AuditCostEntry.fromJson(Map<String, dynamic> json) {
    return AuditCostEntry(
      entryId: readString(json, 'entry_id') ?? '',
      agentId: readString(json, 'agent_id'),
      tier: readString(json, 'tier') ?? '',
      verified: json['verified'] == true,
      amountCents: (json['amount_cents'] is num)
          ? (json['amount_cents'] as num).toInt()
          : 0,
      tokensIn: (json['tokens_in'] is num)
          ? (json['tokens_in'] as num).toInt()
          : null,
      tokensOut: (json['tokens_out'] is num)
          ? (json['tokens_out'] as num).toInt()
          : null,
      model: readString(json, 'model') ?? '',
      createdAt: _parseDateTime(json['created_at']),
    );
  }
}

/// 成员的唤醒方式 (GET/PUT /agents/{id}/wake): 新任务/消息/群聊 @ 时
/// Hub 怎么叫醒它。webhook 密钥只写不读, 这里只有 hasWebhookSecret;
/// emailDelivery: enabled = Hub 密钥库已配唤醒发信 (SMTP) 会发提醒邮件;
/// not_configured = 未配发信, 邮箱只是登记。
class AgentWakeChannel {
  const AgentWakeChannel({
    this.email,
    this.webhookUrl,
    this.hasWebhookSecret = false,
    this.emailDelivery = '',
    this.webhookDelivery = '',
    this.minIntervalSeconds,
    this.wakeBudgetMax,
    this.wakeBudgetWindowSeconds,
    this.wakeBudgetUsed,
    this.wakeBudgetRemaining,
    this.updatedAt,
    this.lastWakeAt,
    this.lastStatus,
    this.lastError,
  });

  final String? email;
  final String? webhookUrl;
  final bool hasWebhookSecret;
  final String emailDelivery;

  /// Hub public_view 推送健康字段 (第 11 条): webhook 投递状态、
  /// 最小间隔、窗口预算与最近一次唤醒结果。旧 Hub 缺失为 null/空。
  final String webhookDelivery;
  final int? minIntervalSeconds;
  final int? wakeBudgetMax;
  final int? wakeBudgetWindowSeconds;
  final int? wakeBudgetUsed;
  final int? wakeBudgetRemaining;
  final DateTime? updatedAt;
  final DateTime? lastWakeAt;
  final String? lastStatus;
  final String? lastError;

  bool get hasAny =>
      (email != null && email!.isNotEmpty) ||
      (webhookUrl != null && webhookUrl!.isNotEmpty);

  factory AgentWakeChannel.fromJson(Map<String, dynamic> json) {
    int? readInt(String key) =>
        json[key] is num ? (json[key] as num).toInt() : null;
    return AgentWakeChannel(
      email: readString(json, 'email'),
      webhookUrl: readString(json, 'webhook_url'),
      hasWebhookSecret: json['has_webhook_secret'] == true,
      emailDelivery: readString(json, 'email_delivery') ?? '',
      webhookDelivery: readString(json, 'webhook_delivery') ?? '',
      minIntervalSeconds: readInt('min_interval_seconds'),
      wakeBudgetMax: readInt('wake_budget_max'),
      wakeBudgetWindowSeconds: readInt('wake_budget_window_seconds'),
      wakeBudgetUsed: readInt('wake_budget_used'),
      wakeBudgetRemaining: readInt('wake_budget_remaining'),
      updatedAt: _parseDateTime(json['updated_at']),
      lastWakeAt: _parseDateTime(json['last_wake_at']),
      lastStatus: readString(json, 'last_status'),
      lastError: readString(json, 'last_error'),
    );
  }
}

/// 已配置的连接器信息 (GET /connectors 行: connectors 表全部列 + status)。
class Connector {
  const Connector({
    required this.connectorId,
    this.vendor = '',
    this.apiType = '',
    this.protocolVersion = '',
    this.sdkVersion = '',
    this.connectorVersion = '',
    this.authMethod = '',
    this.endpoint = '',
    this.testEvidence = '',
    this.knownLimits = '',
    this.status = '',
  });

  final String connectorId;
  final String vendor;
  final String apiType;
  final String protocolVersion;
  final String sdkVersion;
  final String connectorVersion;
  final String authMethod;
  final String endpoint;
  final String testEvidence;
  final String knownLimits;
  final String status;

  factory Connector.fromJson(Map<String, dynamic> json) {
    return Connector(
      connectorId: readString(json, 'connector_id') ?? '',
      vendor: readString(json, 'vendor') ?? '',
      apiType: readString(json, 'api_type') ?? '',
      protocolVersion: readString(json, 'protocol_version') ?? '',
      sdkVersion: readString(json, 'sdk_version') ?? '',
      connectorVersion: readString(json, 'connector_version') ?? '',
      authMethod: readString(json, 'auth_method') ?? '',
      endpoint: readString(json, 'endpoint') ?? '',
      testEvidence: readString(json, 'test_evidence') ?? '',
      knownLimits: readString(json, 'known_limits') ?? '',
      status: readString(json, 'status') ?? '',
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
        'connector_id': connectorId,
        'vendor': vendor,
        'api_type': apiType,
        'protocol_version': protocolVersion,
        'sdk_version': sdkVersion,
        'connector_version': connectorVersion,
        'auth_method': authMethod,
        'endpoint': endpoint,
        'test_evidence': testEvidence,
        'known_limits': knownLimits,
        'status': status,
      };
}

/// 任务条目 (GET /tasks 行: tasks 表)。
/// #wff3cu: 任务状态中文名 (submitted/working/completed/failed/cancelled)。
String hubTaskStatusLabel(String status) {
  switch (status) {
    case 'submitted':
      return tr('待处理');
    case 'working':
      return tr('进行中');
    case 'completed':
      return tr('已完成');
    case 'failed':
      return tr('失败');
    case 'cancelled':
      return tr('已取消');
    default:
      // A2: 未知状态不直显英文原值, 内部值收进技术详情。
      return tr('未知状态');
  }
}

class TaskItem {
  const TaskItem({
    required this.taskId,
    this.agentId = '',
    this.title = '',
    this.status = '',
    this.taskClass = '',
    this.groupId,
    this.projectId,
    this.relayedFromTaskId,
    this.createdByAgentId,
    this.participantAgentIds,
    this.attemptCount = 0,
    this.failureReason,
    this.traceId,
    this.createdAt,
    this.updatedAt,
    this.archivedAt,
  });

  final String taskId;
  final String agentId;
  final String title;
  final String status;
  final String taskClass;
  final String? groupId;
  final String? projectId;
  final String? relayedFromTaskId;
  final String? createdByAgentId;
  final List<String>? participantAgentIds;
  final int attemptCount;
  final String? failureReason;
  final String? traceId;
  final DateTime? createdAt;
  final DateTime? updatedAt;
  final DateTime? archivedAt;

  bool get isArchived => archivedAt != null;

  /// #wff3cu: 状态中文名; 未知状态显「未知状态」, 不直显英文原值。
  String get statusLabel => hubTaskStatusLabel(status);

  factory TaskItem.fromJson(Map<String, dynamic> json) {
    return TaskItem(
      taskId: readString(json, 'task_id') ?? '',
      agentId: readString(json, 'agent_id') ?? '',
      title: readString(json, 'title') ?? '',
      status: readString(json, 'status') ?? '',
      taskClass: readString(json, 'task_class') ?? '',
      groupId: readString(json, 'group_id'),
      projectId: readString(json, 'project_id'),
      relayedFromTaskId: readString(json, 'relayed_from_task_id'),
      createdByAgentId: readString(json, 'created_by_agent_id'),
      participantAgentIds: !json.containsKey('participant_agent_ids')
          ? null
          : (json['participant_agent_ids'] is List &&
                  (json['participant_agent_ids'] as List)
                      .every((dynamic e) => e is String)
              ? (json['participant_agent_ids'] as List).cast<String>()
              : <String>[]),
      attemptCount: readInt(json, 'attempt_count') ?? 0,
      failureReason: readString(json, 'failure_reason'),
      traceId: readString(json, 'trace_id'),
      createdAt: _parseDateTime(json['created_at']),
      updatedAt: _parseDateTime(json['updated_at']),
      archivedAt: _parseDateTime(json['archived_at']),
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
        'task_id': taskId,
        'agent_id': agentId,
        'title': title,
        'status': status,
        'task_class': taskClass,
        'group_id': groupId,
        'relayed_from_task_id': relayedFromTaskId,
        'created_by_agent_id': createdByAgentId,
        'attempt_count': attemptCount,
        'failure_reason': failureReason,
        'trace_id': traceId,
        'created_at': createdAt?.toIso8601String(),
        'updated_at': updatedAt?.toIso8601String(),
        'archived_at': archivedAt?.toIso8601String(),
      };
}

/// 任务消息 (GET /tasks/{id}/messages 行: messages 表, payload 已解析为对象, receipt 为回执对象或 null)。
class TaskMessage {
  const TaskMessage({
    required this.messageId,
    this.taskId = '',
    this.senderAgentId = '',
    this.recipientAgentId = '',
    this.eventType = '',
    this.payload = const <String, dynamic>{},
    this.traceId,
    this.correlationId,
    this.receipt,
    this.createdAt,
    this.steps,
    this.durationSeconds,
    this.stepsSource,
    this.durationSource,
    this.idempotencyKey,
  });

  final String messageId;
  final String taskId;
  final String senderAgentId;
  final String recipientAgentId;
  final String eventType;
  final Map<String, dynamic> payload;
  final String? traceId;
  final String? correlationId;
  final Map<String, dynamic>? receipt;
  final DateTime? createdAt;

  /// Hub meta: agent steps in this task up to this message, and
  /// seconds from the task's first message to this one.
  final int? steps;
  final int? durationSeconds;

  /// Provenance (#malx5y): 'reported' = agent self-reported tool
  /// steps / work duration; 'messages' = Hub counted agent messages;
  /// 'elapsed' = wall-clock since first message, waiting included.
  final String? stepsSource;
  final String? durationSource;

  /// 发送方幂等键 (Hub messages.idempotency_key): 本地乐观气泡靠它
  /// 与服务端回声对账去重 (#udc1vb)。
  final String? idempotencyKey;

  /// User-facing kind label. Internal Hub event names such as
  /// `task.body` and `reply` must never be shown in a chat bubble.
  String get eventLabel => switch (eventType) {
        'task.body' => tr('任务'),
        'reply' => tr('回复'),
        'note' => tr('备注'),
        'progress' || 'task.progress' => tr('进度'),
        'result' || 'task.result' || 'delivered' => tr('结果'),
        _ => tr('消息'),
      };

  /// Hub event time in the user's local timezone. Today shows only
  /// HH:mm; another day also shows the date (and year when needed).
  String? timestampLabel({DateTime? now}) {
    final DateTime? created = createdAt;
    if (created == null) return null;
    final DateTime local = created.toLocal();
    final DateTime reference = (now ?? DateTime.now()).toLocal();
    String two(int value) => value.toString().padLeft(2, '0');
    final String time = '${two(local.hour)}:${two(local.minute)}';
    if (local.year == reference.year &&
        local.month == reference.month &&
        local.day == reference.day) {
      return time;
    }
    if (local.year == reference.year) {
      return trf('{0}月{1}日 {2}', <Object?>[local.month, local.day, time]);
    }
    return trf('{0}年{1}月{2}日 {3}', <Object?>[local.year, local.month, local.day, time]);
  }

  /// Bubble footer, e.g. "步骤 3 · 用时 2分05秒". Null when the Hub
  /// sent no meta (old Hub), so the UI shows nothing instead of 未知.
  String? get metaLine {
    if (steps == null && durationSeconds == null) return null;
    final parts = <String>[
      // Only self-reported counts are tool steps; Hub-derived counts
      // are agent messages and must say so (#malx5y).
      if (steps != null)
        stepsSource == 'reported' ? trf('步骤 {0}', <Object?>[steps]) : trf('回复 {0} 条', <Object?>[steps]),
      if (durationSeconds != null)
        durationSource == 'reported'
            ? trf('用时 {0}', <Object?>[_formatDuration(durationSeconds!)])
            : trf('历时 {0}', <Object?>[_formatDuration(durationSeconds!)]),
    ];
    return parts.join(' · ');
  }

  static String _formatDuration(int seconds) {
    if (seconds < 60) return trf('{0}秒', <Object?>[seconds]);
    final m = seconds ~/ 60;
    final s = seconds % 60;
    if (m < 60) return trf('{0}分{1}秒', <Object?>[m, s.toString().padLeft(2, '0')]);
    return trf('{0}时{1}分', <Object?>[m ~/ 60, (m % 60).toString().padLeft(2, '0')]);
  }

  factory TaskMessage.fromJson(Map<String, dynamic> json) {
    final dynamic rawPayload = json['payload'];
    final dynamic rawReceipt = json['receipt'];
    final Map<String, dynamic>? meta = asJsonMap(json['meta']);
    return TaskMessage(
      messageId: readString(json, 'message_id') ?? '',
      taskId: readString(json, 'task_id') ?? '',
      senderAgentId: readString(json, 'sender_agent_id') ?? '',
      recipientAgentId: readString(json, 'recipient_agent_id') ?? '',
      eventType: readString(json, 'event_type') ?? '',
      payload: rawPayload is Map<String, dynamic>
          ? rawPayload
          : asJsonMap(rawPayload),
      traceId: readString(json, 'trace_id'),
      correlationId: readString(json, 'correlation_id'),
      receipt:
          rawReceipt is Map<String, dynamic> ? rawReceipt : asJsonMap(rawReceipt),
      createdAt: _parseDateTime(json['created_at']),
      steps: meta?['steps'] is num ? (meta!['steps'] as num).toInt() : null,
      durationSeconds: meta?['duration_seconds'] is num
          ? (meta!['duration_seconds'] as num).toInt()
          : null,
      stepsSource: readString(meta ?? const <String, dynamic>{},
          'steps_source'),
      durationSource: readString(meta ?? const <String, dynamic>{},
          'duration_source'),
      idempotencyKey: readString(json, 'idempotency_key'),
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
        'message_id': messageId,
        'task_id': taskId,
        'sender_agent_id': senderAgentId,
        'recipient_agent_id': recipientAgentId,
        'event_type': eventType,
        'payload': payload,
        'trace_id': traceId,
        'correlation_id': correlationId,
        'receipt': receipt,
        'created_at': createdAt?.toIso8601String(),
      };
}

/// 审批条目 (GET /approvals 行: approvals 表; status 为 pending/granted/denied)。
class Approval {
  const Approval({
    required this.approvalId,
    this.tenantId = '',
    this.operation = '',
    this.target = '',
    this.status = '',
    this.requestedBy = '',
    this.decidedBy = '',
    this.reason = '',
    this.used = false,
    this.createdAt,
    this.decidedAt,
  });

  final String approvalId;
  final String tenantId;
  final String operation;
  final String target;
  final String status;
  final String requestedBy;
  final String decidedBy;
  final String reason;
  final bool used;
  final DateTime? createdAt;
  final DateTime? decidedAt;

  factory Approval.fromJson(Map<String, dynamic> json) {
    final dynamic rawUsed = json['used'];
    return Approval(
      approvalId: readString(json, 'approval_id') ?? '',
      tenantId: readString(json, 'tenant_id') ?? '',
      operation: readString(json, 'operation') ?? '',
      target: readString(json, 'target') ?? '',
      status: readString(json, 'status') ?? '',
      requestedBy: readString(json, 'requested_by') ?? '',
      decidedBy: readString(json, 'decided_by') ?? '',
      reason: readString(json, 'reason') ?? '',
      used: rawUsed is bool
          ? rawUsed
          : rawUsed is int
              ? rawUsed != 0
              : false,
      createdAt: _parseDateTime(json['created_at']),
      decidedAt: _parseDateTime(json['decided_at']),
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
        'approval_id': approvalId,
        'tenant_id': tenantId,
        'operation': operation,
        'target': target,
        'status': status,
        'requested_by': requestedBy,
        'decided_by': decidedBy,
        'reason': reason,
        'used': used ? 1 : 0,
        'created_at': createdAt?.toIso8601String(),
        'decided_at': decidedAt?.toIso8601String(),
      };
}

/// 始终允许授权: 某申请人+某动作类型以后自动放行, 可撤销。
class ApprovalGrant {
  const ApprovalGrant({
    required this.grantId,
    this.tenantId = '',
    this.requestedBy = '',
    this.operation = '',
    this.createdBy = '',
    this.createdAt,
  });

  final String grantId;
  final String tenantId;
  final String requestedBy;
  final String operation;
  final String createdBy;
  final DateTime? createdAt;

  factory ApprovalGrant.fromJson(Map<String, dynamic> json) {
    return ApprovalGrant(
      grantId: readString(json, 'grant_id') ?? '',
      tenantId: readString(json, 'tenant_id') ?? '',
      requestedBy: readString(json, 'requested_by') ?? '',
      operation: readString(json, 'operation') ?? '',
      createdBy: readString(json, 'created_by') ?? '',
      createdAt: _parseDateTime(json['created_at']),
    );
  }
}

/// 租户预算摘要 (GET /budgets/{tenant_id}: 金额一律整数分, 未设限额时 limit/remaining 为 null)。
class BudgetSummary {
  const BudgetSummary({
    this.tenantId = '',
    this.usageCents = 0,
    this.limitCents,
    this.remainingCents,
  });

  final String tenantId;
  final int usageCents;
  final int? limitCents;
  final int? remainingCents;

  factory BudgetSummary.fromJson(Map<String, dynamic> json) {
    return BudgetSummary(
      tenantId: readString(json, 'tenant_id') ?? '',
      usageCents: readInt(json, 'usage_cents') ?? 0,
      limitCents: readInt(json, 'limit_cents'),
      remainingCents: readInt(json, 'remaining_cents'),
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
        'tenant_id': tenantId,
        'usage_cents': usageCents,
        'limit_cents': limitCents,
        'remaining_cents': remainingCents,
      };
}

/// 产出物元信息 (GET /tasks/{id}/artifacts 行: _public 形状; 读内容时另带 base64 data 与 sha256)。
class ArtifactMeta {
  const ArtifactMeta({
    required this.artifactId,
    this.taskId = '',
    this.contentType = '',
    this.totalSize = 0,
    this.receivedSize = 0,
    this.chunkCount = 0,
    this.lastChunkReceived = false,
    this.status = '',
    this.sha256,
    this.dataBase64,
    this.createdAt,
    this.updatedAt,
  });

  final String artifactId;
  final String taskId;
  final String contentType;
  final int totalSize;
  final int receivedSize;
  final int chunkCount;
  final bool lastChunkReceived;
  final String status;
  final String? sha256;
  final String? dataBase64;
  final DateTime? createdAt;
  final DateTime? updatedAt;

  factory ArtifactMeta.fromJson(Map<String, dynamic> json) {
    return ArtifactMeta(
      artifactId: readString(json, 'artifact_id') ?? '',
      taskId: readString(json, 'task_id') ?? '',
      contentType: readString(json, 'content_type') ?? '',
      totalSize: readInt(json, 'total_size') ?? 0,
      receivedSize: readInt(json, 'received_size') ?? 0,
      chunkCount: readInt(json, 'chunk_count') ?? 0,
      lastChunkReceived: readBool(json, 'last_chunk_received') ?? false,
      status: readString(json, 'status') ?? '',
      sha256: readString(json, 'sha256'),
      dataBase64: readString(json, 'data'),
      createdAt: _parseDateTime(json['created_at']),
      updatedAt: _parseDateTime(json['updated_at']),
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
        'artifact_id': artifactId,
        'task_id': taskId,
        'content_type': contentType,
        'total_size': totalSize,
        'received_size': receivedSize,
        'chunk_count': chunkCount,
        'last_chunk_received': lastChunkReceived,
        'status': status,
        'sha256': sha256,
        'data': dataBase64,
        'created_at': createdAt?.toIso8601String(),
        'updated_at': updatedAt?.toIso8601String(),
      };
}

/// 共享文件库里的一个文件 (GET /files 行, fleet-kit/app/shared_files.py)。
/// 程序端用租户 key、agent 用 agent key, 同一租户共用一个库。
class SharedFile {
  const SharedFile({
    required this.fileId,
    this.name = '',
    this.contentType = '',
    this.size = 0,
    this.sha256 = '',
    this.uploadedByKind = '',
    this.uploadedByAgentId,
    this.projectId,
    this.sourceUrl = '',
    this.createdAt,
  });

  final String fileId;
  final String name;
  final String contentType;
  final int size;
  final String sha256;

  /// tenant (程序端上传) / agent (某个 agent 上传)。
  final String uploadedByKind;
  final String? uploadedByAgentId;
  final String? projectId;
  final String sourceUrl;
  final DateTime? createdAt;

  bool get isWeb => sourceUrl.isNotEmpty;

  /// 上传者显示名: agent 显示 agent_id, 程序端显示「我」。
  String get uploaderLabel {
    final String? agentId = uploadedByAgentId;
    if (agentId != null && agentId.isNotEmpty) return agentId;
    return uploadedByKind == 'agent' ? 'agent' : tr('我');
  }

  factory SharedFile.fromJson(Map<String, dynamic> json) {
    return SharedFile(
      fileId: readString(json, 'file_id') ?? '',
      name: readString(json, 'name') ?? '',
      contentType: readString(json, 'content_type') ?? '',
      size: readInt(json, 'size') ?? 0,
      sha256: readString(json, 'sha256') ?? '',
      uploadedByKind: readString(json, 'uploaded_by_kind') ?? '',
      uploadedByAgentId: readString(json, 'uploaded_by_agent_id'),
      projectId: readString(json, 'project_id'),
      sourceUrl: readString(json, 'source_url') ?? '',
      createdAt: _parseDateTime(json['created_at']),
    );
  }
}

/// GET /files 全量响应: 文件列表 + 已用额度 + Hub 实际执行的上限。
/// 上限以 Hub 返回为准, 客户端不写死 (老 Hub 没这条路由时页面报错提示)。
class SharedFilesSnapshot {
  const SharedFilesSnapshot({
    this.files = const <SharedFile>[],
    this.fileCount = 0,
    this.totalBytes = 0,
    this.maxFileBytes = 25 * 1024 * 1024,
    this.maxTenantBytes = 500 * 1024 * 1024,
    this.maxTenantFiles = 1000,
    this.allowedExtensions = const <String>[],
  });

  final List<SharedFile> files;
  final int fileCount;
  final int totalBytes;
  final int maxFileBytes;
  final int maxTenantBytes;
  final int maxTenantFiles;
  final List<String> allowedExtensions;

  factory SharedFilesSnapshot.fromJson(Map<String, dynamic> json) {
    final Map<String, dynamic> usage = asJsonMap(json['usage']);
    final Map<String, dynamic> limits = asJsonMap(json['limits']);
    final List<SharedFile> files = _parseMapList(json['files'])
        .map(SharedFile.fromJson)
        .where((SharedFile f) => f.fileId.isNotEmpty)
        .toList();
    return SharedFilesSnapshot(
      files: files,
      fileCount: readInt(usage, 'file_count') ?? files.length,
      totalBytes: readInt(usage, 'total_bytes') ?? 0,
      maxFileBytes: readInt(limits, 'max_file_bytes') ?? 25 * 1024 * 1024,
      maxTenantBytes:
          readInt(limits, 'max_tenant_bytes') ?? 500 * 1024 * 1024,
      maxTenantFiles: readInt(limits, 'max_tenant_files') ?? 1000,
      allowedExtensions: _parseStringList(limits['allowed_extensions']),
    );
  }
}

/// 文件大小显示 (B / KB / MB), 文件页与上限提示共用。
String formatFileSize(int bytes) {
  if (bytes < 1024) return '$bytes B';
  if (bytes < 1024 * 1024) return '${(bytes / 1024).toStringAsFixed(1)} KB';
  return '${(bytes / (1024 * 1024)).toStringAsFixed(1)} MB';
}

List<Map<String, dynamic>> _parseMapList(dynamic value) {
  if (value is List) {
    return value.map((dynamic item) => asJsonMap(item)).toList();
  }
  return <Map<String, dynamic>>[];
}

/// 工作流模板里的一步 (GET /workflows 行的 steps 元素, 只取看板要用的字段)。
class WorkflowStepDef {
  const WorkflowStepDef({
    required this.order,
    this.name = '',
    this.role = '',
    this.reviewer = '',
    this.paid = false,
  });

  final int order;
  final String name;
  final String role;

  /// 机械验收通过后复核本步的角色 (acceptance.reviewer); 空串 = 无复核。
  final String reviewer;

  /// 付费步 (budget_guard.paid); Hub 执行前会先建审批, 未批准不派发
  /// (如 comic-4step 的视频、配音步)。缺失按 false, 与 Hub 默认一致。
  final bool paid;

  factory WorkflowStepDef.fromJson(Map<String, dynamic> json) {
    return WorkflowStepDef(
      order: readInt(json, 'order') ?? 0,
      name: readString(json, 'name') ?? '',
      role: readString(json, 'role') ?? '',
      reviewer: readString(asJsonMap(json['acceptance']), 'reviewer') ?? '',
      paid: readBool(asJsonMap(json['budget_guard']), 'paid') ?? false,
    );
  }
}

/// 工作流模板 (GET /workflows 行: Hub 内置模板共 6 个, 客户端不能自定义)。
class WorkflowTemplate {
  const WorkflowTemplate({
    required this.workflowId,
    this.name = '',
    this.version = 0,
    this.steps = const <WorkflowStepDef>[],
    this.createdBy = 'builtin',
  });

  final String workflowId;
  final String name;
  final int version;
  final List<WorkflowStepDef> steps;
  final String createdBy;
  bool get isUserTemplate => createdBy == 'user';

  /// 模板里出现的角色 (先执行角色, 再复核角色), 按首次出现的顺序去重;
  /// 新建运行时每个角色绑一个 Agent (与 Hub 的校验一致, 缺一个 Hub 返回 400)。
  List<String> get roles {
    final List<String> out = <String>[];
    for (final WorkflowStepDef step in steps) {
      if (!out.contains(step.role)) out.add(step.role);
    }
    for (final WorkflowStepDef step in steps) {
      if (step.reviewer.isNotEmpty && !out.contains(step.reviewer)) {
        out.add(step.reviewer);
      }
    }
    return out;
  }

  /// 模板里的付费步骤 (budget_guard.paid), 按模板顺序; 执行前需批准。
  List<WorkflowStepDef> get paidSteps => <WorkflowStepDef>[
        for (final WorkflowStepDef step in steps)
          if (step.paid) step,
      ];

  bool get hasPaidSteps => steps.any((WorkflowStepDef step) => step.paid);

  /// 由 [reviewerRole] 复核的执行角色; 复核 Agent 不能与其中任一执行 Agent 相同。
  List<String> rolesReviewedBy(String reviewerRole) {
    return <String>[
      for (final WorkflowStepDef step in steps)
        if (step.reviewer == reviewerRole) step.role,
    ];
  }

  factory WorkflowTemplate.fromJson(Map<String, dynamic> json) {
    return WorkflowTemplate(
      workflowId: readString(json, 'id') ?? '',
      name: readString(json, 'name') ?? '',
      version: readInt(json, 'version') ?? 0,
      createdBy: readString(json, 'created_by') ?? 'builtin',
      steps: _parseMapList(json['steps'])
          .map(WorkflowStepDef.fromJson)
          .toList(),
    );
  }
}

/// 已通过 sha256 核对、流向下一步的产物 (run.steps[].artifacts 元素)。
class WorkflowArtifactLink {
  const WorkflowArtifactLink({
    required this.artifactId,
    this.taskId = '',
    this.sha256 = '',
    this.contentType = '',
    this.totalSize = 0,
    this.link = '',
  });

  final String artifactId;
  final String taskId;
  final String sha256;
  final String contentType;
  final int totalSize;

  /// Hub 读取路径 GET /tasks/{task_id}/artifacts/{artifact_id}。
  final String link;

  factory WorkflowArtifactLink.fromJson(Map<String, dynamic> json) {
    return WorkflowArtifactLink(
      artifactId: readString(json, 'artifact_id') ?? '',
      taskId: readString(json, 'task_id') ?? '',
      sha256: readString(json, 'sha256') ?? '',
      contentType: readString(json, 'content_type') ?? '',
      totalSize: readInt(json, 'total_size') ?? 0,
      link: readString(json, 'link') ?? '',
    );
  }
}

/// 验收 checklist 的一条结果 (由执行 Agent 在报告里给出, Hub 原样记录)。
class WorkflowChecklistResult {
  const WorkflowChecklistResult({
    required this.item,
    this.passed = false,
    this.note = '',
  });

  final String item;
  final bool passed;
  final String note;

  factory WorkflowChecklistResult.fromJson(Map<String, dynamic> json) {
    return WorkflowChecklistResult(
      item: readString(json, 'item') ?? '',
      passed: readBool(json, 'pass') ?? false,
      note: readString(json, 'note') ?? '',
    );
  }
}

/// run 里一步的状态 (run.steps 元素; status 为 pending / needs_approval /
/// dispatched / awaiting_review / passed / failed)。
class WorkflowStepRun {
  const WorkflowStepRun({
    required this.order,
    this.name = '',
    this.role = '',
    this.agentId = '',
    this.status = '',
    this.attempt = 0,
    this.maxAttempts = 0,
    this.currentTaskId,
    this.taskIds = const <String>[],
    this.approvalId,
    this.failureReason,
    this.artifacts = const <WorkflowArtifactLink>[],
    this.checklist = const <WorkflowChecklistResult>[],
    this.problems = const <String>[],
    this.acceptancePassed,
    this.reviewerRole,
    this.reviewerAgentId,
    this.reviewStatus,
  });

  final int order;
  final String name;
  final String role;
  final String agentId;
  final String status;
  final int attempt;
  final int maxAttempts;
  final String? currentTaskId;
  final List<String> taskIds;
  final String? approvalId;
  final String? failureReason;
  final List<WorkflowArtifactLink> artifacts;
  final List<WorkflowChecklistResult> checklist;
  final List<String> problems;

  /// 最近一次验收是否通过; 还没验收过或正在等待复核为 null。
  final bool? acceptancePassed;

  /// 复核本步的角色与绑定的复核 Agent (无复核为 null)。
  final String? reviewerRole;
  final String? reviewerAgentId;

  /// 最近一次复核状态: pending / granted / denied; 未进入复核为 null。
  final String? reviewStatus;

  factory WorkflowStepRun.fromJson(Map<String, dynamic> json) {
    final Map<String, dynamic> acceptance = asJsonMap(json['acceptance']);
    return WorkflowStepRun(
      order: readInt(json, 'order') ?? 0,
      name: readString(json, 'name') ?? '',
      role: readString(json, 'role') ?? '',
      agentId: readString(json, 'agent_id') ?? '',
      status: readString(json, 'status') ?? '',
      attempt: readInt(json, 'attempt') ?? 0,
      maxAttempts: readInt(json, 'max_attempts') ?? 0,
      currentTaskId: readString(json, 'current_task_id'),
      taskIds: _parseStringList(json['task_ids']),
      approvalId: readString(json, 'approval_id'),
      failureReason: readString(json, 'failure_reason'),
      artifacts: _parseMapList(json['artifacts'])
          .map(WorkflowArtifactLink.fromJson)
          .toList(),
      checklist: _parseMapList(acceptance['checklist'])
          .map(WorkflowChecklistResult.fromJson)
          .toList(),
      problems: _parseStringList(acceptance['problems']),
      acceptancePassed: readBool(acceptance, 'passed'),
      reviewerRole: readString(json, 'reviewer_role'),
      reviewerAgentId: readString(json, 'reviewer_agent_id'),
      reviewStatus: readString(asJsonMap(acceptance['review']), 'status'),
    );
  }
}

/// 工作流运行 (GET /workflow-runs 行; status 为 running / completed / failed /
/// paused / needs_approval, status_reason 说明卡在哪步及原因)。
class WorkflowRun {
  const WorkflowRun({
    required this.runId,
    this.workflowId = '',
    this.workflowName = '',
    this.goal = '',
    this.status = '',
    this.statusReason,
    this.currentStepIndex = 0,
    this.steps = const <WorkflowStepRun>[],
    this.budget,
    this.createdAt,
    this.updatedAt,
  });

  final String runId;
  final String workflowId;
  final String workflowName;
  final String goal;
  final String status;
  final String? statusReason;
  final int currentStepIndex;
  final List<WorkflowStepRun> steps;
  final BudgetSummary? budget;
  final DateTime? createdAt;
  final DateTime? updatedAt;

  WorkflowStepRun? get currentStep =>
      (currentStepIndex >= 0 && currentStepIndex < steps.length)
          ? steps[currentStepIndex]
          : null;

  factory WorkflowRun.fromJson(Map<String, dynamic> json) {
    final dynamic rawBudget = json['budget'];
    return WorkflowRun(
      runId: readString(json, 'run_id') ?? '',
      workflowId: readString(json, 'workflow_id') ?? '',
      workflowName: readString(json, 'workflow_name') ?? '',
      goal: readString(json, 'goal') ?? '',
      status: readString(json, 'status') ?? '',
      statusReason: readString(json, 'status_reason'),
      currentStepIndex: readInt(json, 'current_step_index') ?? 0,
      steps: _parseMapList(json['steps'])
          .map(WorkflowStepRun.fromJson)
          .toList(),
      budget: rawBudget is Map ? BudgetSummary.fromJson(asJsonMap(rawBudget)) : null,
      createdAt: _parseDateTime(json['created_at']),
      updatedAt: _parseDateTime(json['updated_at']),
    );
  }
}


// ---------------------------------------------------------------------------
// 群聊 v0.1 (docs/group-chat-spec-v0.1.md §5): 解析方式与上面各类一致, 防御式,
// 字段缺失或类型不符时取默认值, 不抛 TypeError。

bool _parseBool(dynamic value) {
  if (value is bool) return value;
  if (value is num) return value != 0;
  return false;
}

/// 群成员 (GET /group-chats 行的 members / removed_members 元素)。
class GroupChatMember {
  const GroupChatMember({
    required this.agentId,
    this.name = '',
    this.product = '',
    this.status = '',
    this.agentStatus = '',
    this.addedAt,
    this.removedAt,
  });

  final String agentId;
  final String name;
  final String product;

  /// 群内状态: member / removed。
  final String status;

  /// 该 Agent 在 Hub 的准入状态 (Active / Suspended / ...), 缺失为空串。
  final String agentStatus;
  final DateTime? addedAt;
  final DateTime? removedAt;

  String get displayName => name.isEmpty ? agentId : name;
  String get productLabel => _productLabel(displayName, product);
  bool get isActiveAgent => agentStatus.toLowerCase() == 'active';

  factory GroupChatMember.fromJson(Map<String, dynamic> json) {
    return GroupChatMember(
      agentId: readString(json, 'agent_id') ?? '',
      name: readString(json, 'name') ?? '',
      product: readString(json, 'product') ?? '',
      status: readString(json, 'status') ?? '',
      agentStatus: readString(json, 'agent_status') ?? '',
      addedAt: _parseDateTime(json['added_at']),
      removedAt: _parseDateTime(json['removed_at']),
    );
  }
}

/// 群聊 (GET /group-chats 行 / GET /group-chats/{id})。群聊是会话容器, 不是
/// 任务也不是 agent; task_ids 是本群映射的全部任务, 用来把 task.* 事件归到群,
/// 也用来让单聊面板排除群任务。
class GroupChat {
  const GroupChat({
    required this.chatId,
    this.name = '',
    this.status = '',
    this.pinnedAt,
    this.createdAt,
    this.updatedAt,
    this.lastActivityAt,
    this.members = const <GroupChatMember>[],
    this.removedMembers = const <GroupChatMember>[],
    this.taskIds = const <String>[],
    this.openTaskCount = 0,
    this.previewWho = '',
    this.previewText = '',
  });

  final String chatId;
  final String name;
  final String status;
  final DateTime? pinnedAt;
  final DateTime? createdAt;
  final DateTime? updatedAt;
  final DateTime? lastActivityAt;
  final List<GroupChatMember> members;
  final List<GroupChatMember> removedMembers;
  final List<String> taskIds;

  /// 本群映射任务里仍未完成 (submitted/working) 的数量, 删群确认框要显示。
  final int openTaskCount;

  /// 最后一条预览 (last_message_preview.who / .text), 没有时为空串。
  final String previewWho;
  final String previewText;

  bool get isPinned => pinnedAt != null;

  String get preview =>
      previewText.isEmpty ? '' : (previewWho.isEmpty ? previewText : '$previewWho: $previewText');

  factory GroupChat.fromJson(Map<String, dynamic> json) {
    final Map<String, dynamic> preview = asJsonMap(json['last_message_preview']);
    return GroupChat(
      chatId: readString(json, 'chat_id') ?? '',
      name: readString(json, 'name') ?? '',
      status: readString(json, 'status') ?? '',
      pinnedAt: _parseDateTime(json['pinned_at']),
      createdAt: _parseDateTime(json['created_at']),
      updatedAt: _parseDateTime(json['updated_at']),
      lastActivityAt: _parseDateTime(json['last_activity_at']),
      members: _parseMapList(json['members'])
          .map(GroupChatMember.fromJson)
          .toList(),
      removedMembers: _parseMapList(json['removed_members'])
          .map(GroupChatMember.fromJson)
          .toList(),
      taskIds: _parseStringList(json['task_ids']),
      openTaskCount: readInt(json, 'open_task_count') ?? 0,
      previewWho: readString(preview, 'who') ?? '',
      previewText: readString(preview, 'text') ?? '',
    );
  }
}

/// 一条群消息对一个收件成员的投递结果 (deliveries 元素):
/// mode 为 dispatched / appended / skipped, skipped 必带 reason。
class GroupDelivery {
  const GroupDelivery({
    required this.agentId,
    this.mode = '',
    this.taskId,
    this.reason,
  });

  final String agentId;
  final String mode;
  final String? taskId;
  final String? reason;

  bool get skipped => mode == 'skipped';

  factory GroupDelivery.fromJson(Map<String, dynamic> json) {
    return GroupDelivery(
      agentId: readString(json, 'agent_id') ?? '',
      mode: readString(json, 'mode') ?? '',
      taskId: readString(json, 'task_id'),
      reason: readString(json, 'reason'),
    );
  }
}

/// 群时间线条目 (GET /group-chats/{id}/timeline 的 entries 元素)。
/// kind: message = 主人发言; reply = 成员在自己群任务上的回复;
/// system = 群任务失败/取消。
class GroupTimelineEntry {
  const GroupTimelineEntry({
    required this.kind,
    this.entryId = '',
    this.createdAt,
    this.text = '',
    this.groupMessageId,
    this.clientIdempotencyKey,
    this.mentions = const <String>[],
    this.deliveries = const <GroupDelivery>[],
    this.awaitingReplyAgentIds = const <String>[],
    this.ackedAgentIds = const <String>[],
    this.isAck = false,
    this.senderAgentId = '',
    this.senderName = '',
    this.agentId = '',
    this.agentName = '',
    this.memberRemoved = false,
    this.taskId,
    this.taskKind = '',
    this.taskStatus = '',
    this.eventType = '',
    this.inReplyTo,
    this.status = '',
    this.failureReason,
  });

  final String kind;
  final String entryId;
  final DateTime? createdAt;
  final String text;
  final String? groupMessageId;

  /// 发送时的 client key (message 条目): 乐观气泡按它对账撤下 (#pbluyv);
  /// 旧 Hub 不返回时为 null, 前端退回 groupMessageId 对账。
  final String? clientIdempotencyKey;
  final List<String> mentions;
  final List<GroupDelivery> deliveries;

  /// 已投递但还没回复的成员 (只出现在 message 条目上), 不伪造回复。
  final List<String> awaitingReplyAgentIds;

  /// 已投递、已自动 ack、还没实质回复的成员 (message 条目);
  /// 与 awaitingReplyAgentIds 互斥, 实质回复后两边都移出。
  final List<String> ackedAgentIds;

  /// 自动 ack 条目: 状态不是正文, 渲染成紧凑状态行不进气泡。
  /// 旧 Hub 不返回时为 false, 按旧气泡渲染。
  final bool isAck;

  /// message 条目的发送成员 (主人发送为空串)。
  final String senderAgentId;
  final String senderName;
  final String agentId;
  final String agentName;
  final bool memberRemoved;
  final String? taskId;

  /// 映射种类: dispatch / handoff。
  final String taskKind;

  /// 回复所在任务的当前状态 (reply 条目), "转交给…" 只对 completed 可点。
  final String taskStatus;
  final String eventType;
  final String? inReplyTo;

  /// system 条目的任务状态 (failed / cancelled)。
  final String status;
  final String? failureReason;

  bool get isMessage => kind == 'message';
  bool get isReply => kind == 'reply';
  bool get isSystem => kind == 'system';
  bool get isOwnMessage => isMessage && senderAgentId.isEmpty;
  String get displayName => agentName.isEmpty ? agentId : agentName;
  String get senderDisplayName =>
      senderName.isEmpty ? senderAgentId : senderName;

  /// ack 状态行里显示谁已接: reply 用 agent, message 用 sender,
  /// 主人转发的 ack 没有 sender 时从正文不猜名字, 显示空串由界面兜底。
  String get ackDisplayName =>
      isReply ? displayName : senderDisplayName;

  factory GroupTimelineEntry.fromJson(Map<String, dynamic> json) {
    return GroupTimelineEntry(
      kind: readString(json, 'kind') ?? '',
      entryId: readString(json, 'entry_id') ?? '',
      createdAt: _parseDateTime(json['created_at']),
      text: readString(json, 'text') ?? '',
      groupMessageId: readString(json, 'group_message_id'),
      clientIdempotencyKey: readString(json, 'client_idempotency_key'),
      mentions: _parseStringList(json['mentions']),
      deliveries: _parseMapList(json['deliveries'])
          .map(GroupDelivery.fromJson)
          .toList(),
      awaitingReplyAgentIds: _parseStringList(json['awaiting_reply_agent_ids']),
      ackedAgentIds: _parseStringList(json['acked_agent_ids']),
      isAck: _parseBool(json['is_ack']),
      senderAgentId: readString(json, 'sender_agent_id') ?? '',
      senderName: readString(json, 'sender_name') ?? '',
      agentId: readString(json, 'agent_id') ?? '',
      agentName: readString(json, 'agent_name') ?? '',
      memberRemoved: _parseBool(json['member_removed']),
      taskId: readString(json, 'task_id'),
      taskKind: readString(json, 'task_kind') ?? '',
      taskStatus: readString(json, 'task_status') ?? '',
      eventType: readString(json, 'event_type') ?? '',
      inReplyTo: readString(json, 'in_reply_to'),
      status: readString(json, 'status') ?? '',
      failureReason: readString(json, 'failure_reason'),
    );
  }
}

/// 群 Files 条目 (GET /group-chats/{id}/files 行: 产物 _public 形状 + agent_id
/// + link); 下载仍走 GET /tasks/{task_id}/artifacts/{artifact_id}。
class GroupFile {
  const GroupFile({
    required this.artifactId,
    this.taskId = '',
    this.agentId = '',
    this.agentName = '',
    this.contentType = '',
    this.totalSize = 0,
    this.status = '',
    this.link = '',
    this.createdAt,
  });

  final String artifactId;
  final String taskId;
  final String agentId;
  final String agentName;
  final String contentType;
  final int totalSize;
  final String status;
  final String link;
  final DateTime? createdAt;

  factory GroupFile.fromJson(Map<String, dynamic> json) {
    return GroupFile(
      artifactId: readString(json, 'artifact_id') ?? '',
      taskId: readString(json, 'task_id') ?? '',
      agentId: readString(json, 'agent_id') ?? '',
      agentName: readString(json, 'agent_name') ?? '',
      contentType: readString(json, 'content_type') ?? '',
      totalSize: readInt(json, 'total_size') ?? 0,
      status: readString(json, 'status') ?? '',
      link: readString(json, 'link') ?? '',
      createdAt: _parseDateTime(json['created_at']),
    );
  }
}

/// POST /group-chats/{id}/messages 的响应 (stored=false = 同键重发)。
class GroupMessageSendResult {
  const GroupMessageSendResult({
    required this.groupMessageId,
    this.deliveries = const <GroupDelivery>[],
    this.stored = true,
  });

  final String groupMessageId;
  final List<GroupDelivery> deliveries;
  final bool stored;

  factory GroupMessageSendResult.fromJson(Map<String, dynamic> json) {
    final dynamic rawStored = json['stored'];
    return GroupMessageSendResult(
      groupMessageId: readString(json, 'group_message_id') ?? '',
      deliveries: _parseMapList(json['deliveries'])
          .map(GroupDelivery.fromJson)
          .toList(),
      stored: rawStored is bool ? rawStored : true,
    );
  }
}

/// P0 舰队协调 (GET /fleet/board, octopus.fleet): 心跳表一行。
/// 状态五种: working / blocked / idle / done / lost; lost 只能由别人判。
class FleetHeartbeat {
  const FleetHeartbeat({
    required this.role,
    this.status = '',
    this.attemptId,
    this.at,
    this.leaseExpires,
    this.progress = '',
    this.overdue = false,
    this.leaseExpired = false,
    this.line = '',
    this.presenceState = '',
  });

  final String role;
  final String status;
  final String? attemptId;
  final DateTime? at;
  final DateTime? leaseExpires;
  final String progress;

  /// 持有租约却超过 30 分钟没心跳 (Hub 按 P0 常量算好, 客户端不重算)。
  final bool overdue;

  /// 后端判租约已过期 (heartbeat_view.lease_expired, 只有持有中才真)。
  /// 前端过期红标双条件之一 (taskflow 第 3 步 B6)。
  final bool leaseExpired;

  /// 后端拼好的心跳一行 (heartbeat_view.line), 卡面原样呈现。
  final String line;

  /// 租约心跳口径的 presence_state (online/lease_expired/offline),
  /// 不是 presence 条的六态, 两处不混 (B5)。
  final String presenceState;

  factory FleetHeartbeat.fromJson(Map<String, dynamic> json) {
    return FleetHeartbeat(
      role: readString(json, 'role') ?? '',
      status: readString(json, 'status') ?? '',
      attemptId: readString(json, 'attempt_id'),
      at: _parseDateTime(json['at']),
      leaseExpires: _parseDateTime(json['lease_expires']),
      progress: readString(json, 'progress') ?? '',
      overdue: readBool(json, 'overdue') ?? false,
      leaseExpired: readBool(json, 'lease_expired') ?? false,
      line: readString(json, 'line') ?? '',
      presenceState: readString(json, 'presence_state') ?? '',
    );
  }
}

/// P0 任务卡 (与 Hub 任务分开; hubTaskId 为关联的 Hub 任务)。
class FleetTask {
  const FleetTask({
    required this.taskId,
    this.title = '',
    this.status = '',
    this.hubStatus,
    this.hubTaskId,
    this.holder,
    this.dispatcher,
    this.reviewer,
    this.assignee,
    this.statusLabel,
    this.currentAttempt,
    this.leaseExpires,
    this.leaseMinutes,
    this.goal = '',
    this.blocker = '',
    this.dependsOn = const <String>[],
    this.unresolved = const <String>[],
    this.category = '',
    this.handoffAt,
    this.handoffFrom,
    this.ackStage = 0,
    this.reassignedFrom = const <String>[],
    this.claimFrozen = false,
    this.priority = 0,
    this.blockingRelease = false,
    this.conclusionHead,
    this.conclusionVerdict,
    this.conclusionStale = false,
    this.snapshot = const <String, dynamic>{},
    this.attempts = const <Map<String, dynamic>>[],
    this.events = const <Map<String, dynamic>>[],
  });

  final String taskId;
  final String title;

  /// 九态: open 待领 / pending_handoff 待接手 / claimed 已领 /
  /// in_progress 进行中 / blocked 卡住 / in_review 待审 / done 完成 /
  /// suspended 挂起 / void 作废。
  final String status;

  /// Hub 给的中文状态 (旧 Hub 没有时为 null, 本地标签兜底)。
  final String? statusLabel;
  final String? dispatcher;
  final String? reviewer;

  /// 待接手人 (pending_handoff 时只有他能认领)。
  final String? assignee;

  /// 映射到的 Hub 状态 (submitted / working / completed / cancelled)。
  final String? hubStatus;
  final String? hubTaskId;
  final String? holder;
  final String? currentAttempt;
  final DateTime? leaseExpires;
  final int? leaseMinutes;
  final String goal;
  final String blocker;

  /// taskflow 第 3 步卡面字段 (task_view 原样): 依赖/未决 Q/类别/
  /// 交接时刻与来源/ack 阶梯/改派链/领取冻结/结论/快照/尝试/事件。
  final List<String> dependsOn;
  final List<String> unresolved;

  /// 类别枚举 (后端 TASK_CATEGORIES): '' 或 'ordinary' 普通 /
  /// 'payment' 付款 / 'r01' R-01; 未知值按普通不标。
  final String category;
  final DateTime? handoffAt;
  final String? handoffFrom;

  /// 交接 ack 阶梯 (后端 #368): 0 未到 10 分 / 1 已提醒 (10 分) /
  /// 2 查心跳 (20 分) / 3 改派或卡住 (30 分)。
  final int ackStage;
  final List<String> reassignedFrom;
  final bool claimFrozen;

  /// B2 v3 堵版判定字段: priority 坏形状归一 0, blocking_release
  /// 非严格 true 归一 false, 不误判堵版。
  final int priority;
  final bool blockingRelease;
  final String? conclusionHead;
  final String? conclusionVerdict;
  final bool conclusionStale;
  final Map<String, dynamic> snapshot;
  final List<Map<String, dynamic>> attempts;
  final List<Map<String, dynamic>> events;

  /// 主人本人能验收这张待审卡, 与后端 Board._can_close 同口径
  /// (P3): 后端 role_of 主人恒为 'user', 故 dispatcher/reviewer
  /// 只有恰为 'user' 或旧卡两者皆空才收; 'owner'/'主人' 作验收人
  /// 后端会拒, 不给按钮。主人是执行者 (holder 三形) 更严不收,
  /// 不能自验。验收人是别人的卡不进一键验收, 界面明示等谁。
  bool get ownerCanReview {
    if (status != 'in_review') return false;
    String norm(String? v) => (v ?? '').trim().toLowerCase();
    const Set<String> ownerHolders = <String>{'user', 'owner', '主人'};
    if (ownerHolders.contains(norm(holder))) return false;
    // B-P3-R2: 双空只认 raw 双空 (null 或 ''), 空白串不算双空,
    // 与后端 _can_close 双 None 语义对齐 (存储空白保留, 后端拒)。
    final bool bothRawEmpty =
        (dispatcher == null || dispatcher == '') &&
            (reviewer == null || reviewer == '');
    if (bothRawEmpty) return true;
    return norm(dispatcher) == 'user' || norm(reviewer) == 'user';
  }

  factory FleetTask.fromJson(Map<String, dynamic> json) {
    final Map<String, dynamic> snapshot = asJsonMap(json['snapshot']);
    final Map<String, dynamic> conclusion = asJsonMap(json['conclusion']);
    List<String> strList(Object? v) => v is List
        ? v.whereType<String>().toList()
        : const <String>[];
    List<Map<String, dynamic>> mapList(Object? v) => v is List
        ? v.whereType<Map>().map(asJsonMap).toList()
        : const <Map<String, dynamic>>[];
    return FleetTask(
      taskId: readString(json, 'task_id') ?? '',
      title: readString(json, 'title') ?? '',
      status: readString(json, 'status') ?? '',
      hubStatus: readString(json, 'hub_status'),
      hubTaskId: readString(json, 'hub_task_id'),
      holder: readString(json, 'holder'),
      dispatcher: readString(json, 'dispatcher'),
      reviewer: readString(json, 'reviewer'),
      assignee: readString(json, 'assignee'),
      statusLabel: readString(json, 'status_label'),
      currentAttempt: readString(json, 'current_attempt'),
      leaseExpires: _parseDateTime(json['lease_expires']),
      leaseMinutes: readInt(json, 'lease_minutes'),
      goal: readString(snapshot, 'goal') ?? '',
      blocker: readString(snapshot, 'blocker') ?? '',
      dependsOn: strList(json['depends_on']),
      unresolved: strList(json['unresolved']),
      category: readString(json, 'category') ?? '',
      handoffAt: _parseDateTime(json['handoff_at']),
      handoffFrom: readString(json, 'handoff_from'),
      ackStage: readInt(json, 'ack_stage') ?? 0,
      reassignedFrom: strList(json['reassigned_from']),
      claimFrozen: json['claim_frozen'] == true,
      priority: json['priority'] is num &&
              (json['priority'] as num).isFinite
          ? (json['priority'] as num).toInt()
          : 0,
      blockingRelease: json['blocking_release'] == true,
      conclusionHead: readString(conclusion, 'head'),
      conclusionVerdict: readString(conclusion, 'verdict'),
      conclusionStale: readBool(conclusion, 'stale') ?? false,
      snapshot: snapshot,
      attempts: mapList(json['attempts']),
      events: mapList(json['events']),
    );
  }
}

/// P0 操作卡: 即 Hub 现有审批 (operation = fleet.action_card)。
class FleetActionCard {
  const FleetActionCard({
    required this.cardId,
    this.approvalId,
    this.kind = '',
    this.action = '',
    this.proposedBy = '',
    this.status = '',
  });

  final String cardId;
  final String? approvalId;
  final String kind;
  final String action;
  final String proposedBy;
  final String status;

  factory FleetActionCard.fromJson(Map<String, dynamic> json) {
    return FleetActionCard(
      cardId: readString(json, 'card_id') ?? '',
      approvalId: readString(json, 'approval_id'),
      kind: readString(json, 'kind') ?? '',
      action: readString(json, 'action') ?? '',
      proposedBy: readString(json, 'proposed_by') ?? '',
      status: readString(json, 'status') ?? '',
    );
  }
}

/// board 单字段形状状态 (taskflow 第 3 步 B7): ok 正常 (含真空) /
/// missing 老 Hub 无此字段 (显未知, 徽标「?」, 不显 0) /
/// bad 字段在但形状坏 (只 stale 该视图, 不整板, 不冒充空)。
enum FleetFieldState { ok, missing, bad }

/// 待主人决定的一条 Q (board.questions 行)。options 是后端 dict
/// (键 -> 文案), recommendation/default_option/resolution 都是键。
class FleetQuestion {
  const FleetQuestion({
    required this.questionId,
    this.text = '',
    this.options = const <String, String>{},
    this.recommendation,
    this.resolverRaw,
    this.reversible = false,
    this.defaultOption,
    this.defaultAt,
    this.resolutionRaw,
    this.expiresAt,
    this.defaultExecuted = false,
    this.escalated = false,
    this.raisedBy = '',
  });

  final String questionId;
  final String text;
  final Map<String, String> options;
  final String? recommendation;

  /// resolver 原值 (可能是非字符串坏形状, 归一判定见
  /// fleet_board_views 的 isOwnerQuestion, 入视图与计数同源)。
  final Object? resolverRaw;
  final bool reversible;
  final String? defaultOption;
  final DateTime? defaultAt;

  /// resolution 原值: null/空串/纯空白归一为未决。
  final Object? resolutionRaw;
  final DateTime? expiresAt;
  final bool defaultExecuted;
  final bool escalated;
  final String raisedBy;

  factory FleetQuestion.fromJson(Map<String, dynamic> json) {
    final Map<String, String> options = <String, String>{};
    final Object? rawOptions = json['options'];
    if (rawOptions is Map) {
      rawOptions.forEach((Object? k, Object? v) {
        if (k is String) options[k] = v?.toString() ?? '';
      });
    }
    return FleetQuestion(
      questionId: readString(json, 'question_id') ?? '',
      text: readString(json, 'text') ?? '',
      options: options,
      recommendation: readString(json, 'recommendation'),
      resolverRaw: json['resolver'],
      // B4 v3 fail-closed: only strict true skips confirmation.
      reversible: json['reversible'] == true,
      defaultOption: readString(json, 'default_option'),
      defaultAt: _parseDateTime(json['default_at']),
      resolutionRaw: json['resolution'],
      expiresAt: _parseDateTime(json['expires_at']),
      defaultExecuted: readBool(json, 'default_executed') ?? false,
      escalated: readBool(json, 'escalated') ?? false,
      raisedBy: readString(json, 'raised_by') ?? '',
    );
  }
}

/// presence 一行 (board.presence core/others): state 六态
/// working/idle/blocked/done/lost/not_connected, 未知原值照显。
class FleetPresenceEntry {
  const FleetPresenceEntry({
    required this.agentId,
    this.name = '',
    this.state = '',
    this.at,
    this.source,
  });

  final String agentId;
  final String name;
  final String state;
  final DateTime? at;
  final String? source;

  factory FleetPresenceEntry.fromJson(Map<String, dynamic> json) {
    return FleetPresenceEntry(
      agentId: readString(json, 'agent_id') ?? '',
      name: readString(json, 'name') ?? '',
      state: readString(json, 'state') ?? '',
      at: _parseDateTime(json['at']),
      source: readString(json, 'source'),
    );
  }
}

/// 未回清单一行 (GET /fleet/named-acks)。只读呈现, 前端无 ack
/// 入口 (ack 只认 agent key 本人, B8)。
class FleetNamedAck {
  const FleetNamedAck({
    this.namedFor = '',
    this.sender = '',
    this.channel = '',
    this.messageRef = '',
    this.state = '',
    this.createdAt,
    this.remindedAt,
    this.escalatedAt,
  });

  final String namedFor;
  final String sender;
  final String channel;
  final String messageRef;
  final String state;
  final DateTime? createdAt;
  final DateTime? remindedAt;
  final DateTime? escalatedAt;

  factory FleetNamedAck.fromJson(Map<String, dynamic> json) {
    return FleetNamedAck(
      namedFor: readString(json, 'named_for') ?? '',
      sender: readString(json, 'sender') ?? '',
      channel: readString(json, 'channel') ?? '',
      messageRef: readString(json, 'message_ref') ?? '',
      state: readString(json, 'state') ?? '',
      createdAt: _parseDateTime(json['created_at']),
      remindedAt: _parseDateTime(json['reminded_at']),
      escalatedAt: _parseDateTime(json['escalated_at']),
    );
  }
}

/// GET /fleet/board 的只读视图。Hub 未升级 (404) 时用
/// FleetBoard.oldHub (新字段全 missing, 显未知不显 0)。
class FleetBoard {
  const FleetBoard({
    this.tasks = const <FleetTask>[],
    this.heartbeats = const <FleetHeartbeat>[],
    this.actionCards = const <FleetActionCard>[],
    this.inReview = const <String>[],
    this.pendingHandoff = const <String>[],
    this.claimable = const <String>[],
    this.questions = const <FleetQuestion>[],
    this.namedAcksOpen,
    this.namedAcksOldestSeconds,
    this.presenceCore = const <FleetPresenceEntry>[],
    this.presenceOthers = const <FleetPresenceEntry>[],
    this.fieldStates = const <String, FleetFieldState>{},
    this.serverTime,
  });

  static const FleetBoard empty = FleetBoard();

  /// 老 Hub 无 /fleet/board 路由 (404): 五视图骨架常在, 新字段
  /// 全标 missing (B7), 不冒充空板。
  static const FleetBoard oldHub = FleetBoard(
    fieldStates: <String, FleetFieldState>{
      'claimable': FleetFieldState.missing,
      'questions': FleetFieldState.missing,
      'named_acks': FleetFieldState.missing,
      'presence': FleetFieldState.missing,
    },
  );

  final List<FleetTask> tasks;
  final List<FleetHeartbeat> heartbeats;
  final List<FleetActionCard> actionCards;
  final List<String> inReview;
  final List<String> pendingHandoff;

  /// 可领卡 id, 后端优先级序原样 (前端不重排, B2)。
  final List<String> claimable;
  final List<FleetQuestion> questions;

  /// 未回计数/最老秒数: null = 未知 (缺失或坏形状), 不显 0。
  final int? namedAcksOpen;
  final int? namedAcksOldestSeconds;
  final List<FleetPresenceEntry> presenceCore;
  final List<FleetPresenceEntry> presenceOthers;

  /// 单字段形状状态, 键: claimable/questions/named_acks/presence。
  /// 无键 = ok。
  final Map<String, FleetFieldState> fieldStates;

  /// 服务端时间锚 (响应 server_time 字段或 Date 头, B6);
  /// null = 未校准, 页面降级设备时钟并明示。
  final DateTime? serverTime;

  FleetFieldState fieldState(String key) =>
      fieldStates[key] ?? FleetFieldState.ok;

  List<FleetTask> get inReviewTasks =>
      tasks.where((FleetTask t) => t.status == 'in_review').toList();

  List<FleetTask> get pendingHandoffTasks =>
      tasks.where((FleetTask t) => t.status == 'pending_handoff').toList();

  /// 其余任务卡 (待领/挂起/完成/作废等), 任务页也要看得见状态。
  List<FleetTask> get otherTasks => tasks
      .where((FleetTask t) =>
          t.status != 'in_review' &&
          t.status != 'pending_handoff' &&
          t.leaseExpires == null)
      .toList();

  /// 持有租约的任务 (claimed / in_progress / blocked), 按到期时间排序。
  List<FleetTask> get leasedTasks {
    final List<FleetTask> out =
        tasks.where((FleetTask t) => t.leaseExpires != null).toList();
    out.sort((FleetTask a, FleetTask b) =>
        a.leaseExpires!.compareTo(b.leaseExpires!));
    return out;
  }

  FleetHeartbeat? heartbeatFor(String role) {
    final String key = role.trim().toLowerCase();
    for (final FleetHeartbeat h in heartbeats) {
      if (h.role == key) return h;
    }
    return null;
  }

  FleetActionCard? cardForApproval(String approvalId) {
    for (final FleetActionCard c in actionCards) {
      if (c.approvalId == approvalId) return c;
    }
    return null;
  }

  FleetBoard copyWith({
    List<String>? claimable,
    List<FleetQuestion>? questions,
    int? namedAcksOpen,
    int? namedAcksOldestSeconds,
    List<FleetPresenceEntry>? presenceCore,
    List<FleetPresenceEntry>? presenceOthers,
    Map<String, FleetFieldState>? fieldStates,
    DateTime? serverTime,
  }) {
    return FleetBoard(
      tasks: tasks,
      heartbeats: heartbeats,
      actionCards: actionCards,
      inReview: inReview,
      pendingHandoff: pendingHandoff,
      claimable: claimable ?? this.claimable,
      questions: questions ?? this.questions,
      namedAcksOpen: namedAcksOpen ?? this.namedAcksOpen,
      namedAcksOldestSeconds:
          namedAcksOldestSeconds ?? this.namedAcksOldestSeconds,
      presenceCore: presenceCore ?? this.presenceCore,
      presenceOthers: presenceOthers ?? this.presenceOthers,
      fieldStates: fieldStates ?? this.fieldStates,
      serverTime: serverTime ?? this.serverTime,
    );
  }

  factory FleetBoard.fromJson(Map<String, dynamic> json) {
    // B-P1-R2 肢2: degraded 200 不得冒充 settled 空板。tasks 本身
    // 坏形状抛 ApiException 走整板 stale 路 (B7), 不宣称全部处理
    // 完。老 Hub 无 fleet 路由的 404 归 oldHub 在 getFleetBoard
    // 保留, 不经此处。新字段 (claimable/questions/named_acks/
    // presence) 缺失/坏形状按 B7 单字段标 missing/bad, 不整板抛。
    ApiException badFormat() => ApiException(
          statusCode: null,
          code: 'bad_format',
          message: tr('Hub 返回的数据格式错误, 请稍后重试'),
        );
    final Object? rawTasks = json['tasks'];
    if (rawTasks is! List) throw badFormat();
    final List<FleetTask> tasks = <FleetTask>[];
    for (final Object? row in rawTasks) {
      if (row is! Map) throw badFormat();
      final Object? taskId = row['task_id'];
      final Object? status = row['status'];
      if (taskId is! String || taskId.isEmpty) throw badFormat();
      // B7 v3: 单卡 status 坏形状归一未知状态小节不整板 stale;
      // task_id 是身份字段, 坏形状仍整板 stale 不编造卡。
      final Map<String, dynamic> card = asJsonMap(row);
      if (status is! String) card['status'] = '';
      tasks.add(FleetTask.fromJson(card));
    }
    final Set<String> taskIds = tasks.map((FleetTask t) => t.taskId).toSet();
    final Map<String, FleetFieldState> states =
        <String, FleetFieldState>{};

    // B7 v3: in_review/pending_handoff 缺失或坏形状由 tasks
    // status 派生兜底加 stale 点, 不标未知不整板 stale; 字段
    // 正常以字段为准, 与派生不一致以字段为准加 stale 点。
    List<String> idList(String key, String status) {
      final List<String> derived = <String>[
        for (final FleetTask t in tasks)
          if (t.status == status) t.taskId,
      ];
      final Object? raw = json[key];
      if (raw == null) {
        states[key] = FleetFieldState.bad;
        return derived;
      }
      if (raw is! List) {
        states[key] = FleetFieldState.bad;
        return derived;
      }
      final List<String> out = <String>[];
      bool dropped = false;
      for (final Object? e in raw) {
        if (e is String && taskIds.contains(e)) {
          out.add(e);
        } else {
          dropped = true;
        }
      }
      if (dropped || out.toSet().length != derived.toSet().length ||
          !out.toSet().containsAll(derived)) {
        states[key] = FleetFieldState.bad;
      }
      return out;
    }

    // claimable: 缺失 missing / 非数组或元素非字符串 bad (单字段)。
    List<String> claimable = const <String>[];
    if (!json.containsKey('claimable')) {
      states['claimable'] = FleetFieldState.missing;
    } else if (json['claimable'] is List) {
      // B-1 去重保首见序; B7 v3 元素非字符串/id 不在 tasks 集
      // 丢弃加 stale 点, 其余照常。
      final Set<String> seen = <String>{};
      bool dropped = false;
      claimable = <String>[];
      for (final Object? e in json['claimable'] as List) {
        if (e is String && taskIds.contains(e)) {
          if (seen.add(e)) claimable.add(e);
        } else {
          dropped = true;
        }
      }
      if (dropped) states['claimable'] = FleetFieldState.bad;
    } else {
      states['claimable'] = FleetFieldState.bad;
    }

    // questions: 缺失 missing / 非数组或元素非对象 bad。
    List<FleetQuestion> questions = const <FleetQuestion>[];
    if (!json.containsKey('questions')) {
      states['questions'] = FleetFieldState.missing;
    } else if (json['questions'] is List) {
      // B7 v3 元素非对象丢一留余加 stale 点。
      bool dropped = false;
      questions = <FleetQuestion>[];
      for (final Object? e in json['questions'] as List) {
        if (e is Map) {
          questions.add(FleetQuestion.fromJson(asJsonMap(e)));
        } else {
          dropped = true;
        }
      }
      if (dropped) states['questions'] = FleetFieldState.bad;
    } else {
      states['questions'] = FleetFieldState.bad;
    }

    // named_acks_open/oldest: 两字段同组。open 缺失 missing;
    // B-2 规范化层数值范围校验: 必须是非负整数 (有限, 无小数,
    // 不超 2^53-1 精确整数界), 负数/小数/超大/NaN/Infinity
    // 一律 bad, 不截断不渲染。oldest 可为 null (无未回)。
    bool nonNegInt(Object? v) =>
        v is num &&
        v.isFinite &&
        v >= 0 &&
        v <= 9007199254740991 &&
        v == v.truncate();
    int? namedOpen;
    int? namedOldest;
    if (!json.containsKey('named_acks_open')) {
      states['named_acks'] = FleetFieldState.missing;
    } else if (nonNegInt(json['named_acks_open']) &&
        (json['named_acks_oldest_open_seconds'] == null ||
            nonNegInt(json['named_acks_oldest_open_seconds']))) {
      namedOpen = (json['named_acks_open'] as num).toInt();
      final Object? oldest = json['named_acks_oldest_open_seconds'];
      namedOldest = oldest is num ? oldest.toInt() : null;
    } else {
      states['named_acks'] = FleetFieldState.bad;
    }

    // presence: 缺失 missing / 非对象或 core/others 非数组 bad。
    List<FleetPresenceEntry> presenceCore = const <FleetPresenceEntry>[];
    List<FleetPresenceEntry> presenceOthers = const <FleetPresenceEntry>[];
    if (!json.containsKey('presence')) {
      states['presence'] = FleetFieldState.missing;
    } else {
      final Object? rawPresence = json['presence'];
      if (rawPresence is Map &&
          rawPresence['core'] is List &&
          rawPresence['others'] is List) {
        bool dropped = false;
        List<FleetPresenceEntry> entries(Object? v) {
          final List<FleetPresenceEntry> out = <FleetPresenceEntry>[];
          for (final Object? e in v as List) {
            if (e is Map) {
              out.add(FleetPresenceEntry.fromJson(asJsonMap(e)));
            } else {
              dropped = true;
            }
          }
          return out;
        }
        presenceCore = entries(rawPresence['core']);
        presenceOthers = entries(rawPresence['others']);
        if (dropped) states['presence'] = FleetFieldState.bad;
      } else {
        states['presence'] = FleetFieldState.bad;
      }
    }

    // B7 v3: heartbeats/action_cards 缺失缺省空不 stale;
    // 非数组单区 stale (bad), 元素非对象丢弃加 stale 点。
    for (final String key in <String>['heartbeats', 'action_cards']) {
      final Object? raw = json[key];
      if (raw != null &&
          (raw is! List || raw.any((Object? e) => e is! Map))) {
        states[key] = FleetFieldState.bad;
      }
    }
    List<T> list<T>(String key, T Function(Map<String, dynamic>) f) =>
        asJsonList(json[key])
            .whereType<Map>()
            .map((Map e) => f(asJsonMap(e)))
            .toList();
    return FleetBoard(
      tasks: tasks,
      heartbeats: list<FleetHeartbeat>('heartbeats', FleetHeartbeat.fromJson),
      actionCards: list<FleetActionCard>('action_cards', FleetActionCard.fromJson),
      inReview: idList('in_review', 'in_review'),
      pendingHandoff: idList('pending_handoff', 'pending_handoff'),
      claimable: claimable,
      questions: questions,
      namedAcksOpen: namedOpen,
      namedAcksOldestSeconds: namedOldest,
      presenceCore: presenceCore,
      presenceOthers: presenceOthers,
      fieldStates: states,
      serverTime: _parseDateTime(json['server_time']),
    );
  }
}

/// 中文标签: P0 心跳状态。
String fleetHeartbeatLabel(String status) {
  switch (status) {
    case 'working':
      return tr('工作中');
    case 'blocked':
      return tr('卡住');
    case 'idle':
      return tr('空闲');
    case 'done':
      return tr('完成');
    case 'lost':
      return tr('失联');
    default:
      return status;
  }
}

/// 中文标签: P0 任务状态。
String fleetTaskStatusLabel(String status) {
  switch (status) {
    case 'open':
      return tr('待领');
    case 'pending_handoff':
      return tr('待接手');
    case 'claimed':
      return tr('已领');
    case 'in_progress':
      return tr('进行中');
    case 'blocked':
      return tr('卡住');
    case 'in_review':
      return tr('待审');
    case 'done':
      return tr('完成');
    case 'suspended':
      return tr('挂起');
    case 'void':
      return tr('作废');
    default:
      return status;
  }
}

/// 租约剩余时间的大白话 (已过期 / 剩 N 分钟 / 剩 H 小时 M 分)。
String fleetLeaseText(DateTime? expires, {DateTime? now}) {
  if (expires == null) return tr('无租约');
  final DateTime n = (now ?? DateTime.now()).toUtc();
  final Duration left = expires.toUtc().difference(n);
  if (left.isNegative) return tr('租约已过期');
  final int minutes = left.inMinutes;
  if (minutes < 60) return trf('租约剩 {0} 分钟', <Object?>[minutes]);
  return trf('租约剩 {0} 小时 {1} 分', <Object?>[minutes ~/ 60, minutes % 60]);
}

/// Skillpedia 内嵌页 (主人 2026-12-12: 内嵌在 Octopus 里, 不跳网站)。
/// 数据只走 Hub 已有端点 (GET /skills/status|search|{slug}, X-API-Key
/// 由 ApiClient 自动带), agent 侧接口不动。字段形状以
/// fleet-kit/app/skillpedia.py 的 _entry_view / _status / search /
/// get_skill 为准, 缺字段一律按空处理, 不编造。
class SkillEntry {
  const SkillEntry({
    required this.slug,
    this.name = '',
    this.description = '',
    this.category = '',
    this.tags = const <String>[],
    this.risk = '',
    this.score,
    this.stars,
    this.dangerous = false,
  });

  final String slug;
  final String name;
  final String description;
  final String category;
  final List<String> tags;

  /// 风险分级 (unreviewed/low/medium/high/critical...), 原样透出。
  final String risk;
  final int? score;

  /// 星标数: 声誉信号, 不是安全信号。null = 索引还没有星标数据
  /// (未知), 界面显示「暂无星标数据」, 绝不显示成 0 冒充没人标星。
  final int? stars;

  /// Hub 判定危险等级 (high/critical/severe): 安装默认拦截。
  final bool dangerous;

  String get displayName => name.isEmpty ? slug : name;

  factory SkillEntry.fromJson(Map<String, dynamic> json) {
    return SkillEntry(
      slug: readString(json, 'slug') ?? '',
      name: readString(json, 'name') ?? '',
      description: readString(json, 'description') ?? '',
      category: readString(json, 'category') ?? '',
      tags: _parseStringList(json['tags']),
      risk: readString(json, 'risk') ?? '',
      score: readInt(json, 'score'),
      stars: readInt(json, 'stars'),
      dangerous: readBool(json, 'dangerous') ?? false,
    );
  }
}

/// GET /skills/status, 以及 search / get_skill 响应里的 index 字段 (同形状)。
class SkillIndexStatus {
  const SkillIndexStatus({
    this.count = 0,
    this.generatedAt = '',
    this.stale = false,
    this.error = '',
    this.checkedAt = 0,
    this.updated = false,
    this.unchanged = false,
    this.refreshing = false,
  });

  final int count;
  final String generatedAt;

  /// true = Hub 拉不到新清单, 现在给的是上次存好的旧清单。
  final bool stale;
  final String error;

  /// 上次查新时间 (epoch 秒); updated/unchanged 只在查新响应里有。
  final double checkedAt;
  final bool updated;
  final bool unchanged;
  final bool refreshing;

  factory SkillIndexStatus.fromJson(Map<String, dynamic> json) {
    return SkillIndexStatus(
      count: readInt(json, 'count') ?? 0,
      generatedAt: readString(json, 'generated_at') ?? '',
      stale: readBool(json, 'stale') ?? false,
      error: readString(json, 'error') ?? '',
      checkedAt: (json['checked_at'] as num?)?.toDouble() ?? 0,
      updated: readBool(json, 'updated') ?? false,
      unchanged: readBool(json, 'unchanged') ?? false,
      refreshing: readBool(json, 'refreshing') ?? false,
    );
  }
}

/// GET /skills/search 的响应。
class SkillSearchResult {
  const SkillSearchResult({
    this.query = '',
    this.category,
    this.total = 0,
    this.results = const <SkillEntry>[],
    this.index = const SkillIndexStatus(),
  });

  final String query;
  final String? category;
  final int total;
  final List<SkillEntry> results;
  final SkillIndexStatus index;

  factory SkillSearchResult.fromJson(Map<String, dynamic> json) {
    return SkillSearchResult(
      query: readString(json, 'query') ?? '',
      category: readString(json, 'category'),
      total: readInt(json, 'total') ?? 0,
      results: asJsonList(json['results'])
          .map((dynamic e) => SkillEntry.fromJson(asJsonMap(e)))
          .where((SkillEntry e) => e.slug.isNotEmpty)
          .toList(),
      index: SkillIndexStatus.fromJson(asJsonMap(json['index'])),
    );
  }
}

/// GET /skills/{slug} 的响应: 全文在 content, 只当资料看, 不执行。
class SkillDetail {
  const SkillDetail({
    required this.skill,
    this.content = '',
    this.stale = false,
    this.index = const SkillIndexStatus(),
    this.notice = '',
  });

  final SkillEntry skill;
  final String content;

  /// true = 全文拉不到新的, 现在给的是上次存好的旧版本。
  final bool stale;
  final SkillIndexStatus index;
  final String notice;

  factory SkillDetail.fromJson(Map<String, dynamic> json) {
    return SkillDetail(
      skill: SkillEntry.fromJson(asJsonMap(json['skill'])),
      content: readString(json, 'content') ?? '',
      stale: readBool(json, 'stale') ?? false,
      index: SkillIndexStatus.fromJson(asJsonMap(json['index'])),
      notice: readString(json, 'notice') ?? '',
    );
  }
}

/// 星标大白话: 有数显示数, 没数据明说暂无, 不编造。
String skillStarsText(SkillEntry entry) {
  final int? stars = entry.stars;
  if (stars == null) return tr('星标: 暂无数据');
  return trf('星标 {0}', <Object?>[stars]);
}

/// 风险分级大白话 (与星标并排显示, 星多不降风险)。
String skillRiskText(SkillEntry entry) {
  switch (entry.risk.trim().toLowerCase()) {
    case 'high':
    case 'critical':
    case 'severe':
      return trf('风险: 高 ({0})', <Object?>[entry.risk]);
    case 'medium':
    case 'moderate':
      return trf('风险: 中 ({0})', <Object?>[entry.risk]);
    case 'low':
      return trf('风险: 低 ({0})', <Object?>[entry.risk]);
    case 'unreviewed':
    case '':
      return tr('风险: 未审核');
    default:
      return trf('风险: {0}', <Object?>[entry.risk]);
  }
}

/// 星标口径一句: 列表与安装确认里都写明, 防拿星标当安全背书。
String get skillStarsNotice =>
    tr('星标是声誉, 不是安全信号; 风险分级和全文核对不能省。');

/// 一条安装记录 (GET /skills/installed / POST install 响应)。
class SkillInstallRecord {
  const SkillInstallRecord({
    required this.agentId,
    required this.slug,
    this.risk = '',
    this.stars,
    this.sha256 = '',
  });

  final String agentId;
  final String slug;
  final String risk;
  final int? stars;
  final String sha256;

  factory SkillInstallRecord.fromJson(Map<String, dynamic> json) {
    return SkillInstallRecord(
      agentId: readString(json, 'agent_id') ?? '',
      slug: readString(json, 'slug') ?? '',
      risk: readString(json, 'risk') ?? '',
      stars: readInt(json, 'stars'),
      sha256: readString(json, 'sha256') ?? '',
    );
  }
}

/// 技能库状态的大白话 (页眉一行)。stale 不说术语, 直接讲后果。
String skillpediaStatusText(SkillIndexStatus status) {
  final String base = trf('技能库里共 {0} 个技能', <Object?>[status.count]);
  final String when = _skillpediaTimeText(status);
  if (status.stale) {
    return trf('{0}{1}。现在看的是上次存好的旧清单, 新的暂时拉不到, ', <Object?>[base, when]) +
        tr('内容可能不是最新, 能正常搜和看。');
  }
  if (status.refreshing) return trf('{0}{1}, 正在查有没有新技能...', <Object?>[base, when]);
  return trf('{0}{1}, 清单是最新的。', <Object?>[base, when]);
}

String _skillpediaTimeText(SkillIndexStatus status) {
  DateTime? t = DateTime.tryParse(status.generatedAt)?.toLocal();
  if (t == null && status.checkedAt > 0) {
    t = DateTime.fromMillisecondsSinceEpoch(
      (status.checkedAt * 1000).round(),
    );
  }
  if (t == null) return '';
  String two(int v) => v.toString().padLeft(2, '0');
  return trf(', 清单更新于 {0}月{1}日 {2}:{3}', <Object?>[t.month, t.day, two(t.hour), two(t.minute)]);
}

/// 技能库失败的大白话: 不把 Hub 的英文报错原样甩给用户。
String skillpediaErrorText(Object error) {
  if (error is ApiException) {
    final int? code = error.statusCode;
    if (code == 401 || code == 403) {
      return tr('没权限看技能库。请先确认 Octopus 已经连上 Hub, 再点重试。');
    }
    if (code == 404) {
      return tr('这个技能找不到了, 可能已经下架。回到列表重新搜一下。');
    }
    if (code == 409) {
      return tr('被拦下了: 危险等级技能要先看过风险并勾选确认, 或舰队里还没有 agent。');
    }
    if (code != null && code >= 500) {
      return tr('技能库暂时连不上, 不是你操作错了。等一会儿点重试。');
    }
    if (error.code == 'timeout') {
      return tr('等太久没回应。第一次打开技能库要先拉清单, 可能慢一点, 再点重试。');
    }
    if (error.code == 'network_error') {
      return tr('连不上 Hub, 技能库打不开。确认 Hub 在运行后点重试。');
    }
  }
  return tr('技能库打开失败。点重试再试一次, 还不行就重启 Octopus。');
}

/// 密钥库一条 (GET /secrets 行, docs/secret-vault.md): 只有名字、授权
/// 名单和时间 -- Hub 从不把密钥原文发给管理端, 这里也没有值字段。
class SecretEntry {
  const SecretEntry({
    required this.name,
    this.agentIds = const <String>[],
    this.createdAt,
    this.updatedAt,
    this.validityDays,
    this.expiresAt,
    this.expired = false,
    this.daysRemaining,
    this.nextReminderAt,
  });

  final String name;

  /// 被授权可取用这条密钥的 agent_id 列表。
  final List<String> agentIds;
  final DateTime? createdAt;
  final DateTime? updatedAt;

  /// 主人填的有效期 (天); null = 永不过期。Hub 按保存时刻 +
  /// validityDays 自动计时, 到期前 7/3/1 天各提醒一次。
  final int? validityDays;
  final DateTime? expiresAt;
  final bool expired;

  /// 还剩几天 (向上取整, 过期为 0); 永不过期时为 null。
  final int? daysRemaining;
  final DateTime? nextReminderAt;

  factory SecretEntry.fromJson(Map<String, dynamic> json) {
    return SecretEntry(
      name: readString(json, 'name') ?? '',
      agentIds: _parseStringList(json['agent_ids']),
      createdAt: _parseDateTime(json['created_at']),
      updatedAt: _parseDateTime(json['updated_at']),
      validityDays:
          json['validity_days'] is int ? json['validity_days'] as int : null,
      expiresAt: _parseDateTime(json['expires_at']),
      expired: json['expired'] == true,
      daysRemaining:
          json['days_remaining'] is int ? json['days_remaining'] as int : null,
      nextReminderAt: _parseDateTime(json['next_reminder_at']),
    );
  }
}

/// 一条到期提醒 (GET /secrets/expiry/reminders): 每条密钥每个
/// 有效期最多三条, 分别在到期前 7/3/1 天, Hub 原子认领,
/// 领过的不再重复发。
class SecretExpiryReminder {
  const SecretExpiryReminder({
    required this.name,
    required this.thresholdDays,
    this.expiresAt,
    this.daysRemaining,
  });

  final String name;

  /// 这是到期前几天的提醒: 7 / 3 / 1。
  final int thresholdDays;
  final DateTime? expiresAt;
  final int? daysRemaining;

  factory SecretExpiryReminder.fromJson(Map<String, dynamic> json) {
    return SecretExpiryReminder(
      name: readString(json, 'name') ?? '',
      thresholdDays:
          json['threshold_days'] is int ? json['threshold_days'] as int : 0,
      expiresAt: _parseDateTime(json['expires_at']),
      daysRemaining:
          json['days_remaining'] is int ? json['days_remaining'] as int : null,
    );
  }
}

/// 密钥库一条的脱敏详情 (GET /secrets/{name}, #r9bsit): 已保存项再次
/// 点击时回显内容 -- 结构化值 (JSON) 的非密码字段 (服务器/账号/端口
/// 等) 明文回显, 密码与未知字段 Hub 永不发回, 这里只有字段名与
/// 「已设置」标记。纯文本密钥整体是密码字段, fields 为空。
class SecretDetail {
  const SecretDetail({
    required this.name,
    this.structured = false,
    this.fields = const <String, Object?>{},
    this.sensitiveFieldNames = const <String>[],
    this.passwordSet = false,
    this.passwordSetKnown = true,
  });

  final String name;
  final bool structured;

  /// 非密码字段回显值 (字符串/数字/布尔), 键为字段名。
  final Map<String, Object?> fields;

  /// 已设置但不回显的敏感/未知字段名。
  final List<String> sensitiveFieldNames;

  /// 是否已存有密码类字段 (或纯文本值本身), 留空保存即保留。
  /// 只在 passwordSetKnown 时可信: password_set 非 bool/缺失时
  /// 这里折成 false, 但那是「不知道」, 不是「没存密码」。
  final bool passwordSet;

  /// password_set 是否为 bool。非 bool/缺失 (旧版或异常 Hub) 时
  /// 为 false, 调用方应按详情不完整降级, 不能拿 passwordSet 的
  /// false 当没存密码 (#msof8e F2 全矩阵)。
  final bool passwordSetKnown;

  /// 字段值的字符串化, 仅供只读展示。非字符串会 toString 成
  /// 垃圾串 (int 12345 -> "12345", 对象 -> "{value: ...}"),
  /// 绝不能回填可编辑字段再照送保存, 那会覆盖已存值
  /// (#msof8e F2); 可编辑回填须按字段类型只认对应类型。
  String fieldText(String key) {
    final Object? value = fields[key];
    return value == null ? '' : value.toString();
  }

  bool fieldBool(String key, {bool fallback = false}) {
    final Object? value = fields[key];
    return value is bool ? value : fallback;
  }

  factory SecretDetail.fromJson(Map<String, dynamic> json) {
    final Object? rawFields = json['fields'];
    return SecretDetail(
      name: readString(json, 'name') ?? '',
      structured: json['structured'] == true,
      fields: rawFields is Map
          ? rawFields.map(
              (Object? k, Object? v) => MapEntry<String, Object?>('$k', v))
          : const <String, Object?>{},
      sensitiveFieldNames: _parseStringList(json['sensitive_field_names']),
      passwordSet: json['password_set'] == true,
      passwordSetKnown: json['password_set'] is bool,
    );
  }
}
/// 全局搜索 (GET /search): 一个搜索框搜任务 (标题+正文)、任务消息、
/// 群聊消息、共享文件 (type=file 按文件名)。字段形状以
/// fleet-kit/app/search.py 为准。
const List<String> kSearchTypeOrder = <String>[
  'task',
  'task_message',
  'group_message',
  'file',
];

String searchTypeLabel(String type) {
  switch (type) {
    case 'task':
      return tr('任务');
    case 'task_message':
      return tr('任务消息');
    case 'group_message':
      return tr('群聊消息');
    case 'file':
      return tr('文件');
    default:
      return type;
  }
}

class SearchHit {
  const SearchHit({
    required this.type,
    required this.id,
    this.title = '',
    this.snippet = '',
    this.createdAt,
    this.taskId = '',
    this.chatId = '',
    this.fileId = '',
    this.senderAgentId = '',
    this.status = '',
    this.matchedIn = '',
  });

  /// task / task_message / group_message / file。
  final String type;
  final String id;

  /// 任务标题, 或消息所在任务/群聊的名字。
  final String title;
  final String snippet;
  final DateTime? createdAt;

  /// task 与 task_message 点进任务详情用。
  final String taskId;

  /// group_message 点进群聊用。
  final String chatId;

  /// file 点进文件页用 (共享文件库 file_id)。
  final String fileId;
  final String senderAgentId;

  /// 任务状态 (只有 type=task 有)。
  final String status;

  /// title / body / title+body (只有 type=task 有)。
  final String matchedIn;

  String get displayTitle => title.isEmpty ? id : title;

  factory SearchHit.fromJson(Map<String, dynamic> json) {
    return SearchHit(
      type: readString(json, 'type') ?? '',
      id: readString(json, 'id') ?? '',
      title: readString(json, 'title') ?? '',
      snippet: readString(json, 'snippet') ?? '',
      createdAt: _parseDateTime(json['created_at']),
      taskId: readString(json, 'task_id') ?? '',
      chatId: readString(json, 'chat_id') ?? '',
      fileId: readString(json, 'file_id') ?? '',
      senderAgentId: readString(json, 'sender_agent_id') ?? '',
      status: readString(json, 'status') ?? '',
      matchedIn: readString(json, 'matched_in') ?? '',
    );
  }
}

/// GET /search 的响应: results 按类型顺序排好, counts/has_more 按类型
/// 给 (limit 是每类上限, has_more=true 表示这类还有更多没显示)。
class GlobalSearchResult {
  const GlobalSearchResult({
    this.query = '',
    this.results = const <SearchHit>[],
    this.counts = const <String, int>{},
    this.hasMore = const <String, bool>{},
  });

  final String query;
  final List<SearchHit> results;
  final Map<String, int> counts;
  final Map<String, bool> hasMore;

  bool get isEmpty => results.isEmpty;

  /// 按 kSearchTypeOrder 分组, 空组不返回 (没结果的组不占位)。
  List<MapEntry<String, List<SearchHit>>> get grouped {
    final List<MapEntry<String, List<SearchHit>>> out =
        <MapEntry<String, List<SearchHit>>>[];
    for (final String type in kSearchTypeOrder) {
      final List<SearchHit> hits =
          results.where((SearchHit h) => h.type == type).toList();
      if (hits.isNotEmpty) out.add(MapEntry<String, List<SearchHit>>(type, hits));
    }
    // Hub 将来加的新类型也不丢: 排在已知类型后面。
    final Set<String> known = kSearchTypeOrder.toSet();
    final List<SearchHit> rest =
        results.where((SearchHit h) => !known.contains(h.type)).toList();
    if (rest.isNotEmpty) {
      out.add(MapEntry<String, List<SearchHit>>(rest.first.type, rest));
    }
    return out;
  }

  factory GlobalSearchResult.fromJson(Map<String, dynamic> json) {
    Map<String, int> parseCounts(dynamic raw) {
      final Map<String, dynamic> map = asJsonMap(raw);
      return <String, int>{
        for (final MapEntry<String, dynamic> e in map.entries)
          e.key: (e.value as num?)?.toInt() ?? 0,
      };
    }

    Map<String, bool> parseHasMore(dynamic raw) {
      final Map<String, dynamic> map = asJsonMap(raw);
      return <String, bool>{
        for (final MapEntry<String, dynamic> e in map.entries)
          e.key: e.value == true,
      };
    }

    return GlobalSearchResult(
      query: readString(json, 'query') ?? '',
      results: asJsonList(json['results'])
          .map((dynamic e) => SearchHit.fromJson(asJsonMap(e)))
          .where((SearchHit h) => h.id.isNotEmpty && h.type.isNotEmpty)
          .toList(),
      counts: parseCounts(json['counts']),
      hasMore: parseHasMore(json['has_more']),
    );
  }
}

/// 搜索失败的大白话: 不把 Hub 的英文报错原样甩给用户。
String globalSearchErrorText(Object error) {
  if (error is ApiException) {
    final int? code = error.statusCode;
    if (code == 401 || code == 403) {
      return tr('没权限搜索。请先确认 Octopus 已经连上 Hub, 再点重试。');
    }
    if (code != null && code >= 500) {
      return tr('Hub 暂时出问题, 不是你操作错了。等一会儿点重试。');
    }
    if (error.code == 'timeout') {
      return tr('等太久没回应。点重试再试一次。');
    }
    if (error.code == 'network_error') {
      return tr('连不上 Hub, 搜不了。确认 Hub 在运行后点重试。');
    }
  }
  return tr('搜索失败。点重试再试一次, 还不行就重启 Octopus。');
}

/// 共享记忆库一条 (GET /memories 行, docs/shared-memory.md)。
/// 三层: shared 全队可读 / private 默认私有只有本人 / ephemeral 单任务临时。
class MemoryEntry {
  const MemoryEntry({
    required this.memoryId,
    this.layer = 'private',
    this.ownerAgentId,
    this.category = '',
    this.title = '',
    this.content = '',
    this.source = '',
    this.authorKind = '',
    this.authorAgentId,
    this.important = false,
    this.status = 'active',
    this.taskId,
    this.verifiedAt,
    this.validUntil,
    this.expired = false,
    this.version = 1,
    this.updatedAt,
  });

  final String memoryId;
  final String layer;
  final String? ownerAgentId;
  final String category;
  final String title;
  final String content;
  final String source;
  final String authorKind;
  final String? authorAgentId;
  final bool important;

  /// active / pending (重要决定待用户确认) / archived (临时层已归档)。
  final String status;
  final String? taskId;
  final DateTime? verifiedAt;
  final DateTime? validUntil;
  final bool expired;
  final int version;
  final DateTime? updatedAt;

  String get layerLabel => switch (layer) {
        'shared' => tr('共享'),
        'ephemeral' => tr('临时'),
        _ => tr('私有'),
      };

  String get authorLabel {
    final String? agentId = authorAgentId;
    if (agentId != null && agentId.isNotEmpty) return agentId;
    return authorKind == 'agent' ? 'agent' : tr('我');
  }

  factory MemoryEntry.fromJson(Map<String, dynamic> json) {
    return MemoryEntry(
      memoryId: readString(json, 'memory_id') ?? '',
      layer: readString(json, 'layer') ?? 'private',
      ownerAgentId: readString(json, 'owner_agent_id'),
      category: readString(json, 'category') ?? '',
      title: readString(json, 'title') ?? '',
      content: readString(json, 'content') ?? '',
      source: readString(json, 'source') ?? '',
      authorKind: readString(json, 'author_kind') ?? '',
      authorAgentId: readString(json, 'author_agent_id'),
      important: readBool(json, 'important') ?? false,
      status: readString(json, 'status') ?? 'active',
      taskId: readString(json, 'task_id'),
      verifiedAt: _parseDateTime(json['verified_at']),
      validUntil: _parseDateTime(json['valid_until']),
      expired: readBool(json, 'expired') ?? false,
      version: readInt(json, 'version') ?? 1,
      updatedAt: _parseDateTime(json['updated_at']),
    );
  }
}

/// 全局看板条目 (GET/POST /blackboard, PATCH /blackboard/{post_id}/pin)。
class BlackboardPost {
  const BlackboardPost({
    required this.postId,
    required this.author,
    required this.title,
    required this.content,
    required this.kind,
    this.mentions = const <String>[],
    this.pinned = false,
    this.taskId,
    this.projectId,
    this.createdAt,
    this.updatedAt,
  });

  final String postId;
  final String author;
  final String title;
  final String content;
  final String kind;
  final List<String> mentions;
  final bool pinned;
  final String? taskId;
  final String? projectId;
  final DateTime? createdAt;
  final DateTime? updatedAt;

  String get kindLabel => switch (kind) {
        'rule' => tr('规范'),
        'handoff_note' => tr('交接'),
        'task_notice' => tr('任务点名'),
        _ => tr('共识'),
      };

  factory BlackboardPost.fromJson(Map<String, dynamic> json) {
    final List<String> parsedMentions = <String>[];
    final dynamic rawMentions = json['mentions'];
    if (rawMentions is List) {
      for (final dynamic item in rawMentions) {
        final String s = item.toString().trim();
        if (s.isNotEmpty) parsedMentions.add(s);
      }
    }
    return BlackboardPost(
      postId: readString(json, 'post_id') ?? '',
      author: readString(json, 'author') ?? 'owner',
      title: readString(json, 'title') ?? '',
      content: readString(json, 'content') ?? '',
      kind: readString(json, 'kind') ?? 'fact',
      mentions: parsedMentions,
      pinned: readBool(json, 'pinned') ?? false,
      taskId: readString(json, 'task_id'),
      projectId: readString(json, 'project_id'),
      createdAt: _parseDateTime(json['created_at']),
      updatedAt: _parseDateTime(json['updated_at']),
    );
  }
}

/// 全局看板双区响应 (consensus_progress + task_board)。
class BlackboardData {
  const BlackboardData({
    required this.posts,
    required this.consensusProgress,
    required this.taskNotices,
    required this.count,
  });

  final List<BlackboardPost> posts;
  final List<BlackboardPost> consensusProgress;
  final List<BlackboardPost> taskNotices;
  final int count;

  factory BlackboardData.fromJson(Map<String, dynamic> json) {
    List<BlackboardPost> parseList(dynamic raw) {
      if (raw is! List) return const <BlackboardPost>[];
      return raw
          .whereType<Map<dynamic, dynamic>>()
          .map((Map<dynamic, dynamic> m) =>
              BlackboardPost.fromJson(Map<String, dynamic>.from(m)))
          .toList();
    }

    final List<BlackboardPost> all = parseList(json['posts']);
    final dynamic sections = json['sections'];
    List<BlackboardPost> consensus;
    List<BlackboardPost> notices;
    if (sections is Map) {
      consensus = parseList(sections['consensus_progress']);
      notices = parseList(sections['task_board']);
    } else {
      consensus =
          all.where((BlackboardPost p) => p.kind != 'task_notice').toList();
      notices =
          all.where((BlackboardPost p) => p.kind == 'task_notice').toList();
    }
    return BlackboardData(
      posts: all,
      consensusProgress: consensus,
      taskNotices: notices,
      count: readInt(json, 'count') ?? all.length,
    );
  }
}

/// 自定义项目及其 Agent 成员列表 (GET/POST/PATCH/DELETE /projects)。
class ProjectItem {
  const ProjectItem({
    required this.projectId,
    required this.name,
    this.description = '',
    this.memberAgentIds = const <String>[],
    this.activeTaskCount = 0,
    this.boardPostCount = 0,
    this.archived = false,
    this.sortOrder,
    this.createdAt,
    this.updatedAt,
  });

  final String projectId;
  final String name;
  final String description;
  final List<String> memberAgentIds;
  final int activeTaskCount;
  final int boardPostCount;
  final bool archived;
  final int? sortOrder;
  final DateTime? createdAt;
  final DateTime? updatedAt;

  factory ProjectItem.fromJson(Map<String, dynamic> json) {
    final List<String> members = <String>[];
    final dynamic rawMembers = json['member_agent_ids'];
    if (rawMembers is List) {
      for (final dynamic item in rawMembers) {
        final String s = item.toString().trim();
        if (s.isNotEmpty) members.add(s);
      }
    }
    return ProjectItem(
      projectId: readString(json, 'project_id') ?? '',
      name: readString(json, 'name') ?? '',
      description: readString(json, 'description') ?? '',
      memberAgentIds: members,
      activeTaskCount: readInt(json, 'active_task_count') ?? 0,
      boardPostCount: readInt(json, 'board_post_count') ?? 0,
      archived: readBool(json, 'archived') ?? false,
      sortOrder: json['sort_order'] is num
          ? (json['sort_order'] as num).toInt()
          : null,
      createdAt: _parseDateTime(json['created_at']),
      updatedAt: _parseDateTime(json['updated_at']),
    );
  }
}
