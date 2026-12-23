import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/thin_client.dart';

/// 默认云端启动门: fresh/unset/cloud/configLost 永不启内置 Hub,
/// 只有 explicit local 才启; 云端失败不降本地。
void main() {
  test('resolution mapping: fresh cloud is unset, embedded is local', () {
    expect(
        hubModeStateForResolution(
            isEmbedded: false, configLost: false, hasCredentials: false),
        HubModeState.unset);
    expect(
        hubModeStateForResolution(
            isEmbedded: false, configLost: false, hasCredentials: true),
        HubModeState.cloud);
    expect(
        hubModeStateForResolution(
            isEmbedded: true, configLost: false, hasCredentials: false),
        HubModeState.local);
    expect(
        hubModeStateForResolution(
            isEmbedded: true, configLost: true, hasCredentials: true),
        HubModeState.unknownOrCorrupt);
  });

  test('only local destinations start embedded hub', () {
    for (final HubModeState mode in HubModeState.values) {
      for (final ProbeResult probe in ProbeResult.values) {
        final HubDestination d = decideHubDestination(mode, probe);
        expect(shouldStartEmbeddedHub(d), mode == HubModeState.local,
            reason: '$mode/$probe -> $d');
      }
    }
  });

  test('cloud offline never downgrades to local', () {
    final HubDestination d =
        decideHubDestination(HubModeState.cloud, ProbeResult.offline);
    expect(d, HubDestination.offlineReadOnly);
    expect(shouldStartEmbeddedHub(d), isFalse);
  });
}
