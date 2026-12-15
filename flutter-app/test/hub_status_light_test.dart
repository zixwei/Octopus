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
    expect(ok.$1, '已连接 · 本地 Hub');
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

  test('Hub 状态灯补漏: 隧道 starting/off 黄, connecting/restarting 黄, stopped/idle 红, remote 不红', () {
    // 隧道开关开但还在连接 / 没跑起来: 黄, 不能报一切正常。
    final tunnelStarting = hubStatusView(
      sse: EventStreamStatus.connected,
      hubMode: HubMode.embedded,
      hubPhase: EmbeddedHubPhase.ready,
      tunnelOn: true,
      tunnelPhase: TunnelPhase.starting,
    );
    expect(tunnelStarting.$1, '隧道连接中');
    expect(tunnelStarting.$2, AppColors.statusAmber);

    final tunnelOff = hubStatusView(
      sse: EventStreamStatus.connected,
      hubMode: HubMode.embedded,
      hubPhase: EmbeddedHubPhase.ready,
      tunnelOn: true,
      tunnelPhase: TunnelPhase.off,
    );
    expect(tunnelOff.$1, '隧道未启动');
    expect(tunnelOff.$2, AppColors.statusAmber);

    // 开关关时忽略隧道相位, 仍绿。
    final tunnelIgnored = hubStatusView(
      sse: EventStreamStatus.connected,
      hubMode: HubMode.embedded,
      hubPhase: EmbeddedHubPhase.ready,
      tunnelOn: false,
      tunnelPhase: TunnelPhase.failed,
    );
    expect(tunnelIgnored.$2, AppColors.statusGreen);

    final connecting = hubStatusView(
      sse: EventStreamStatus.connecting,
      hubMode: HubMode.embedded,
      hubPhase: EmbeddedHubPhase.ready,
      tunnelOn: false,
      tunnelPhase: TunnelPhase.off,
    );
    expect(connecting.$2, AppColors.statusAmber);

    final restarting = hubStatusView(
      sse: EventStreamStatus.connected,
      hubMode: HubMode.embedded,
      hubPhase: EmbeddedHubPhase.restarting,
      tunnelOn: false,
      tunnelPhase: TunnelPhase.off,
    );
    expect(restarting.$2, AppColors.statusAmber);

    for (final phase in <EmbeddedHubPhase>[
      EmbeddedHubPhase.stopped,
      EmbeddedHubPhase.idle,
    ]) {
      final down = hubStatusView(
        sse: EventStreamStatus.disconnected,
        hubMode: HubMode.embedded,
        hubPhase: phase,
        tunnelOn: false,
        tunnelPhase: TunnelPhase.off,
      );
      expect(down.$1, '未连接');
      expect(down.$2, AppColors.statusRed);
    }

    // remote 模式没有内嵌 Hub 相位: SSE 断开黄, 连上绿, 永不红。
    final remoteDown = hubStatusView(
      sse: EventStreamStatus.disconnected,
      hubMode: HubMode.remote,
      hubPhase: EmbeddedHubPhase.idle,
      tunnelOn: false,
      tunnelPhase: TunnelPhase.off,
    );
    expect(remoteDown.$2, AppColors.statusAmber);

    final remoteOk = hubStatusView(
      sse: EventStreamStatus.connected,
      hubMode: HubMode.remote,
      hubPhase: EmbeddedHubPhase.idle,
      tunnelOn: false,
      tunnelPhase: TunnelPhase.off,
    );
    expect(remoteOk.$1, '已连接 · 云端 Hub');
    expect(remoteOk.$2, AppColors.statusGreen);
  });

  test('Hub 状态灯备注连接方式: 云端忽略本地隧道, 隧道通了备注隧道', () {
    // 上云后本地隧道开关残留 true、隧道没启动是正常状态:
    // 云端直连正常一律绿灯备注云端 Hub, 不能报「隧道未启动」黄灯。
    for (final phase in <TunnelPhase>[
      TunnelPhase.off,
      TunnelPhase.starting,
      TunnelPhase.failed,
      TunnelPhase.reconnecting,
    ]) {
      final cloud = hubStatusView(
        sse: EventStreamStatus.connected,
        hubMode: HubMode.remote,
        hubPhase: EmbeddedHubPhase.idle,
        tunnelOn: true,
        tunnelPhase: phase,
      );
      expect(cloud.$1, '已连接 · 云端 Hub');
      expect(cloud.$2, AppColors.statusGreen);
    }

    // 本地 Hub + 隧道已通: 绿灯备注隧道。
    final viaTunnel = hubStatusView(
      sse: EventStreamStatus.connected,
      hubMode: HubMode.embedded,
      hubPhase: EmbeddedHubPhase.ready,
      tunnelOn: true,
      tunnelPhase: TunnelPhase.connected,
    );
    expect(viaTunnel.$1, '已连接 · 隧道');
    expect(viaTunnel.$2, AppColors.statusGreen);
  });
}
