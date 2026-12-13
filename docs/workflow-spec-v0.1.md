> 落地状态: 本规格已实现, 见 PR #60 (feat/workflow-v0.1, commit d2c4128, 2026-12-10 合入 main 0466b05)。以下为原始规格全文, 写作时基线为 main a7e201c, 未改动。

# Octopus 工作流功能规格 v0.1

来源:用户 2026-12-10 01:08 ET 定,流水线就是工作流,放进 Octopus.不抄 museko 代码,那个库原地址 404,改名后的库无开源协议,只能借原理重新实现.

范围:只做 Windows 版,确认能用再做 Chrome 插件、APP、Mac.基线 main a7e201c,PR #57 已合入,v0.1.0 已发布.

## 1. 现状核实

- Hub 已有单任务分发:fleet-kit/app/orchestration/__init__.py,状态 submitted -> working -> completed/failed/cancelled,异步派发,幂等键,group_id,relayed_from_task_id,预算,审批,产物分块上传 T14.
- Flutter Windows 客户端已有任务、Agent、审批、预算、连接器页,lib/core/models.dart 有 TaskItem.
- 工作流功能不存在:代码里搜不到 workflow/pipeline,只有 relay chain 和 audit hash chain,不是多步串联.

## 2. 定义

工作流 = 一个带顺序的步骤清单,上一步的产物就是下一步的输入,跑完才算完成.

- workflow: id, name, version, steps[], created_by
- step: order, name, agent_id/role, input_from(previous_artifact|user_input|fixed_text), prompt_template, acceptance, retry_max, budget_guard, on_fail(stop|retry|escalate)
- run: id, workflow_id, status(running|completed|failed|paused|needs_approval), current_step_index, group_id = run id, 每步状态和产物链接

内置模板 v0.1 只给两个 (2026-12-13 主人令扩到 6 个, 见下):
- 2 步试点:研究 -> 产出,用于先接两个 Agent 测通.
- 4 步漫剧:剧本 -> 分镜 -> 视频 -> 配音,上一步产物进下一步.
- 3 步代码开发:需求拆解 -> 编码 -> 测试.
- 3 步内容创作:选题大纲 -> 成稿 -> 配图.
- 3 步数据调研:采集 -> 分析 -> 报告.
- 3 步客服跟进:问题归类 -> 回复草稿 -> 跟进确认.
工作流页模板卡片一键添加:点「用这个模板」预选打开新建对话框,目标和角色绑定可改.

## 3. 触发和推进

- 用户在 Windows 客户端一句话下目标,POST /workflows/{id}/runs,Hub 建 run,第一步走现有 create_task 派发,group_id 写 run id,幂等键防重建.
- 上一步 completed 后 Hub 自动判验收,通过才派下一步,输入里带上一步产物链接,不用人复制粘贴.
- 验收不是 Muse 主观说了算,每步验收写死在定义里:产物必须存在且 sha 对得上,checklist 由执行 Agent 在报告里逐条给结果,有 reviewer 时走现有 approvals 表由复核 Agent 批,不过不进下一步.
- 失败按 G-11:同一失败最多试 2 次,第 2 次必须改点什么,仍失败就停在 failed 或 needs_approval,不静默丢任务,失败原因写进任务卡.

## 4. 额度护栏

- 每步派发前先查 budgets,超预算或要付费的步先建审批,run 停在 needs_approval,等用户批了再派,没批不调付费接口.
- 密钥不放客户端,不放前端,只走 Hub 已有连接器和授权路径.
- 只跑内置模板,不开放任意多步、任意 Agent 组合.

## 5. 看板

Flutter Windows 新增工作流页,一屏显示:run 列表、当前步、卡在哪步及原因、每步状态、预算剩多少、产物链接、验收结果.只被动查,不发日报,不推消息.

Chrome 插件 v0.1 不做.

## 6. 验收标准

- 2 步试点跑通:研究产物进第二步,第二步产物可下载,sha 对得上.
- 4 步漫剧跑通:四步顺序不可跳步,中途一步失败重试 1 次后仍失败,run 停住不继续,原因可见.
- 预算超限时 run 停在 needs_approval,不派发,不扣费.
- 幂等:同一 run 重发不建第二个 run,同一 步重派不建第二个任务.
- Hub 测试全过,Flutter 测试全过,静态检查 0 错 0 警告.
- 不抄外部仓库代码,不引入无协议代码.

## 7. 落地顺序

- 先等 23 条 bug 修复 PR 落地,再把本规格交给 Quick 起草 diff,避免同文件冲突.
- Quick 只返回 diff,本机核验并跑测试后开 PR,走 wuse 独立复核 PASS 和用户验收 PASS 再合 main.
