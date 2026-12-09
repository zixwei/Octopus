import 'dart:convert';

import 'api_client.dart';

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

/// 注册到 Hub 的 Agent 信息 (GET /agents 行: 见 fleet-kit/app/storage, agents 表)。
class Agent {
  const Agent({
    required this.agentId,
    this.name = '',
    this.endpoint = '',
    this.capabilities = const <String>[],
    this.status = '',
    this.presence = '',
    this.lastSeenAt,
    this.subscriptionStatus = '',
    this.isDemo = false,
  });

  final String agentId;
  final String name;
  final String endpoint;
  final List<String> capabilities;
  final String status;
  final String presence;
  final DateTime? lastSeenAt;
  /// GET /agents 派生字段, 取值以 Hub 为准 (valid / missing / expired / ...), 缺失为空串。
  final String subscriptionStatus;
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
      lastSeenAt: _parseDateTime(json['last_seen_at']),
      subscriptionStatus: readString(json, 'subscription_status') ?? '',
      isDemo: rawDemo is bool
          ? rawDemo
          : rawDemo is num
              ? rawDemo != 0
              : false,
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
        'agent_id': agentId,
        'name': name,
        'endpoint': endpoint,
        'capabilities': capabilities,
        'status': status,
        'presence': presence,
        'last_seen_at': lastSeenAt?.toIso8601String(),
        'subscription_status': subscriptionStatus,
        'is_demo': isDemo,
      };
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
class TaskItem {
  const TaskItem({
    required this.taskId,
    this.agentId = '',
    this.title = '',
    this.status = '',
    this.taskClass = '',
    this.groupId,
    this.relayedFromTaskId,
    this.createdByAgentId,
    this.attemptCount = 0,
    this.failureReason,
    this.traceId,
    this.createdAt,
    this.updatedAt,
  });

  final String taskId;
  final String agentId;
  final String title;
  final String status;
  final String taskClass;
  final String? groupId;
  final String? relayedFromTaskId;
  final String? createdByAgentId;
  final int attemptCount;
  final String? failureReason;
  final String? traceId;
  final DateTime? createdAt;
  final DateTime? updatedAt;

  factory TaskItem.fromJson(Map<String, dynamic> json) {
    return TaskItem(
      taskId: readString(json, 'task_id') ?? '',
      agentId: readString(json, 'agent_id') ?? '',
      title: readString(json, 'title') ?? '',
      status: readString(json, 'status') ?? '',
      taskClass: readString(json, 'task_class') ?? '',
      groupId: readString(json, 'group_id'),
      relayedFromTaskId: readString(json, 'relayed_from_task_id'),
      createdByAgentId: readString(json, 'created_by_agent_id'),
      attemptCount: readInt(json, 'attempt_count') ?? 0,
      failureReason: readString(json, 'failure_reason'),
      traceId: readString(json, 'trace_id'),
      createdAt: _parseDateTime(json['created_at']),
      updatedAt: _parseDateTime(json['updated_at']),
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

  factory TaskMessage.fromJson(Map<String, dynamic> json) {
    final dynamic rawPayload = json['payload'];
    final dynamic rawReceipt = json['receipt'];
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
