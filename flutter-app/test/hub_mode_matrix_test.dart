import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/thin_client.dart';

void main() {
  test('matrix_unset_success', () {
    expect(decideHubDestination(HubModeState.unset, ProbeResult.success), HubDestination.cloudLogin);
  });
  test('matrix_unset_unauthorized', () {
    expect(decideHubDestination(HubModeState.unset, ProbeResult.unauthorized), HubDestination.cloudLogin);
  });
  test('matrix_unset_upgradeRequired', () {
    expect(decideHubDestination(HubModeState.unset, ProbeResult.upgradeRequired), HubDestination.upgradePrompt);
  });
  test('matrix_unset_offline', () {
    expect(decideHubDestination(HubModeState.unset, ProbeResult.offline), HubDestination.offlineReadOnly);
  });
  test('matrix_cloud_success', () {
    expect(decideHubDestination(HubModeState.cloud, ProbeResult.success), HubDestination.cloud);
  });
  test('matrix_cloud_unauthorized', () {
    expect(decideHubDestination(HubModeState.cloud, ProbeResult.unauthorized), HubDestination.cloudLogin);
  });
  test('matrix_cloud_upgradeRequired', () {
    expect(decideHubDestination(HubModeState.cloud, ProbeResult.upgradeRequired), HubDestination.upgradePrompt);
  });
  test('matrix_cloud_offline', () {
    expect(decideHubDestination(HubModeState.cloud, ProbeResult.offline), HubDestination.offlineReadOnly);
  });
  test('matrix_local_success', () {
    expect(decideHubDestination(HubModeState.local, ProbeResult.success), HubDestination.local);
  });
  test('matrix_local_unauthorized', () {
    expect(decideHubDestination(HubModeState.local, ProbeResult.unauthorized), HubDestination.local);
  });
  test('matrix_local_upgradeRequired', () {
    expect(decideHubDestination(HubModeState.local, ProbeResult.upgradeRequired), HubDestination.localWithUpgradeNotice);
  });
  test('matrix_local_offline', () {
    expect(decideHubDestination(HubModeState.local, ProbeResult.offline), HubDestination.local);
  });
  test('matrix_unknown_success', () {
    expect(decideHubDestination(HubModeState.unknownOrCorrupt, ProbeResult.success), HubDestination.cloudLogin);
  });
  test('matrix_unknown_unauthorized', () {
    expect(decideHubDestination(HubModeState.unknownOrCorrupt, ProbeResult.unauthorized), HubDestination.cloudLogin);
  });
  test('matrix_unknown_upgradeRequired', () {
    expect(decideHubDestination(HubModeState.unknownOrCorrupt, ProbeResult.upgradeRequired), HubDestination.cloudLogin);
  });
  test('matrix_unknown_offline', () {
    expect(decideHubDestination(HubModeState.unknownOrCorrupt, ProbeResult.offline), HubDestination.cloudLoginOfflineNotice);
  });
  test('matrix_stale_success', () {
    expect(decideHubDestination(HubModeState.staleLocalNoData, ProbeResult.success), HubDestination.cloudLogin);
  });
  test('matrix_stale_unauthorized', () {
    expect(decideHubDestination(HubModeState.staleLocalNoData, ProbeResult.unauthorized), HubDestination.cloudLogin);
  });
  test('matrix_stale_upgradeRequired', () {
    expect(decideHubDestination(HubModeState.staleLocalNoData, ProbeResult.upgradeRequired), HubDestination.cloudLogin);
  });
  test('matrix_stale_offline', () {
    expect(decideHubDestination(HubModeState.staleLocalNoData, ProbeResult.offline), HubDestination.cloudLoginOfflineNotice);
  });

  test('parse_unknown_mode_fail_closed', () {
    expect(parseHubMode('garbage', localDataComplete: true), HubModeState.unknownOrCorrupt);
    expect(parseHubMode('local', localDataComplete: false), HubModeState.staleLocalNoData);
  });
}
