/// #3 thin-client design v3 (B2/B3/B4 + outbox persistence).
/// Pure logic only; UI wiring consumes these decisions.
library;

import 'dart:convert';

/// One queued offline write. The idempotency key is generated once at
/// enqueue time and must survive restart unchanged (B1).
class OutboxEntry {
  const OutboxEntry({
    required this.key,
    required this.kind,
    required this.payload,
    required this.createdAt,
  });

  final String key; // canonical UUIDv4
  final String kind;
  final Map<String, Object?> payload;
  final DateTime createdAt;

  Map<String, Object?> toJson() => {
        'key': key,
        'kind': kind,
        'payload': payload,
        'created_at': createdAt.toUtc().toIso8601String(),
      };

  static OutboxEntry fromJson(Map<String, Object?> json) => OutboxEntry(
        key: json['key'] as String,
        kind: json['kind'] as String,
        payload: (json['payload'] as Map).cast<String, Object?>(),
        createdAt: DateTime.parse(json['created_at'] as String),
      );

  static String encodeAll(List<OutboxEntry> entries) =>
      jsonEncode(entries.map((e) => e.toJson()).toList());

  static List<OutboxEntry> decodeAll(String raw) =>
      (jsonDecode(raw) as List)
          .map((e) => OutboxEntry.fromJson((e as Map).cast<String, Object?>()))
          .toList();
}

final RegExp kUuidV4Pattern = RegExp(
    r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$');

/// B2: offline banner. "Data as of" is the OLDEST fetched_at among cached
/// categories (conservative). Missing categories are named and excluded;
/// all missing shows no time at all.
class OfflineBanner {
  const OfflineBanner({required this.asOf, required this.missing});

  final DateTime? asOf; // null when nothing cached
  final List<String> missing;

  bool get hasData => asOf != null;

  static OfflineBanner fromCache(Map<String, DateTime?> fetchedAtByCategory) {
    final present = fetchedAtByCategory.values.whereType<DateTime>().toList()
      ..sort();
    final missing = fetchedAtByCategory.entries
        .where((e) => e.value == null)
        .map((e) => e.key)
        .toList();
    return OfflineBanner(
        asOf: present.isEmpty ? null : present.first, missing: missing);
  }
}

/// B3: hub mode decision, fail-closed.
enum HubModeState { unset, cloud, local, unknownOrCorrupt, staleLocalNoData }

enum ProbeResult { success, unauthorized, upgradeRequired, offline }

enum HubDestination {
  cloudLogin,
  cloud,
  local,
  upgradePrompt,
  offlineReadOnly,
  cloudLoginOfflineNotice,
  localWithUpgradeNotice,
}

/// 5x4 matrix from design v3 A7. Unknown/corrupt/stale-local always
/// fail-closed to cloud login; never starts embedded hub, never creates
/// local data, never rewrites hub.json.
HubDestination decideHubDestination(HubModeState mode, ProbeResult probe) {
  switch (mode) {
    case HubModeState.local:
      return probe == ProbeResult.upgradeRequired
          ? HubDestination.localWithUpgradeNotice
          : HubDestination.local;
    case HubModeState.cloud:
      switch (probe) {
        case ProbeResult.success:
          return HubDestination.cloud;
        case ProbeResult.unauthorized:
          return HubDestination.cloudLogin;
        case ProbeResult.upgradeRequired:
          return HubDestination.upgradePrompt;
        case ProbeResult.offline:
          return HubDestination.offlineReadOnly; // never drops to local
      }
    case HubModeState.unset:
      switch (probe) {
        case ProbeResult.success:
        case ProbeResult.unauthorized:
          return HubDestination.cloudLogin;
        case ProbeResult.upgradeRequired:
          return HubDestination.upgradePrompt;
        case ProbeResult.offline:
          return HubDestination.offlineReadOnly;
      }
    case HubModeState.unknownOrCorrupt:
    case HubModeState.staleLocalNoData:
      return probe == ProbeResult.offline
          ? HubDestination.cloudLoginOfflineNotice
          : HubDestination.cloudLogin;
  }
}

/// Map a startup resolution onto the matrix input. configLost is
/// fail-closed (unknownOrCorrupt); fresh cloud without credentials
/// is unset (cloud login form); embedded explicit choice is local.
HubModeState hubModeStateForResolution({
  required bool isEmbedded,
  required bool configLost,
  required bool hasCredentials,
}) {
  if (configLost) return HubModeState.unknownOrCorrupt;
  if (isEmbedded) return HubModeState.local;
  return hasCredentials ? HubModeState.cloud : HubModeState.unset;
}

/// Only a local destination may start the embedded Hub; every
/// cloud/offline/login destination stops it and never downgrades
/// a cloud failure to a local empty Hub.
bool shouldStartEmbeddedHub(HubDestination destination) =>
    destination == HubDestination.local ||
    destination == HubDestination.localWithUpgradeNotice;

/// Parse persisted hubMode; anything unrecognized is fail-closed input.
HubModeState parseHubMode(String? raw, {required bool localDataComplete}) {
  switch (raw) {
    case null:
    case '':
      return HubModeState.unset;
    case 'cloud':
      return HubModeState.cloud;
    case 'local':
      return localDataComplete
          ? HubModeState.local
          : HubModeState.staleLocalNoData;
    default:
      return HubModeState.unknownOrCorrupt;
  }
}

/// B4: dual-entry probe failover budget. Per-entry timeout 3s, entries
/// probed in parallel, switch after 2 consecutive failed rounds with 5s
/// backoff between rounds: worst decision 3+5+3=11s, +4s connect = 15s.
class ProbeFailover {
  static const Duration perEntryTimeout = Duration(seconds: 3);
  static const Duration roundBackoff = Duration(seconds: 5);
  static const Duration connectBudget = Duration(seconds: 4);
  static const int failedRoundsToSwitch = 2;

  static Duration get worstDecisionTime =>
      perEntryTimeout + roundBackoff + perEntryTimeout + connectBudget;

  int _failedRounds = 0;
  bool get shouldSwitch => _failedRounds >= failedRoundsToSwitch;

  /// Record one parallel round; returns true when a switch is due.
  bool recordRound({required bool anyEntryOk}) {
    _failedRounds = anyEntryOk ? 0 : _failedRounds + 1;
    return shouldSwitch;
  }
}
