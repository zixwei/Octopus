import 'package:octopus/core/embedded_hub.dart';
import 'package:octopus/core/event_stream.dart';
import 'package:octopus/core/tunnel.dart';
import 'package:octopus/main.dart';
import 'package:octopus/theme/app_theme.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('Hub 状态灯: 正常绿 / 未连接红 / 已连但异常黄', () {
    final ok = hubStatusView(
      sse: EventStreamStatus.connected,
      hubMode: HubMode.embedded,
      hubPhase: EmbeddedHubPhase.ready,
      tunnelOn: false,
      tunnelPhase: TunnelPhase.off,
    );
    expect(ok.$1, '已连接');
    expect(ok.$2, AppColors.statusGreen);

    final down = hubStatusView(
      sse: EventStreamStatus.disconnected,
      hubMode: HubMode.embedded,
      hubPhase: EmbeddedHubPhase.failed,
      tunnelOn: false,
      tunnelPhase: TunnelPhase.off,
    );
    expect(down.$1, '未连接');
    expect(down.$2, AppColors.statusRed);

    final sseDown = hubStatusView(
      sse: EventStreamStatus.disconnected,
      hubMode: HubMode.embedded,
      hubPhase: EmbeddedHubPhase.ready,
      tunnelOn: false,
      tunnelPhase: TunnelPhase.off,
    );
    expect(sseDown.$2, AppColors.statusAmber);

    final tunnelBad = hubStatusView(
      sse: EventStreamStatus.connected,
      hubMode: HubMode.embedded,
      hubPhase: EmbeddedHubPhase.ready,
      tunnelOn: true,
      tunnelPhase: TunnelPhase.failed,
    );
    expect(tunnelBad.$1, '隧道异常');
    expect(tunnelBad.$2, AppColors.statusAmber);
  });
}
