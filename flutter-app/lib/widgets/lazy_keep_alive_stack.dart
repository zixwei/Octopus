import 'package:flutter/material.dart';

import 'motion.dart';

/// 懒保活页面栈 (高延迟优化): 访问过的页保活在 IndexedStack
/// 里, 切走不销毁 State, 切回不重拉数据不转圈; 未访问的页
/// 只放占位, builder 不调用, 启动时不齐发所有页的请求。
/// children 槽位固定、key 稳定, 索引永不错位。已保活页的
/// widget 配置随父级 rebuild 更新 (initialTab/topBanner 经
/// didUpdateWidget 生效)。数据新鲜度: SSE 页自刷新; 无 SSE 页
/// (Skillpedia/文件/记忆/工作流/预算/密钥库/工具) 靠壳层
/// visit 代际在切回时静默重拉 (B-FRESH), 不转圈不丢 State。
class LazyKeepAliveStack extends StatefulWidget {
  const LazyKeepAliveStack({
    super.key,
    required this.index,
    required this.builders,
  });

  final int index;
  final List<Widget Function()> builders;

  @override
  State<LazyKeepAliveStack> createState() => _LazyKeepAliveStackState();
}

class _LazyKeepAliveStackState extends State<LazyKeepAliveStack> {
  final Set<int> _visited = <int>{};

  @override
  Widget build(BuildContext context) {
    _visited.add(widget.index);
    return IndexedStack(
      index: widget.index,
      children: <Widget>[
        for (int i = 0; i < widget.builders.length; i++)
          if (_visited.contains(i))
            KeyedSubtree(
              key: ValueKey<int>(i),
              child: PageEnter(
                active: i == widget.index,
                child: widget.builders[i](),
              ),
            )
          else
            SizedBox.shrink(key: ValueKey<String>('unvisited-$i')),
      ],
    );
  }
}
