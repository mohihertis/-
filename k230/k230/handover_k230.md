# K230 小型桌面陪伴机器人交接说明（更新：2026-08-04）

本文件用于阶段03（会话驱动伴随行为）完成后的交接与下一步衔接。

## 1) 当前里程碑

- 阶段02（表情/渲染）已稳定保留：`ping/state/assistant` 串口主干兼容、系统状态与表情状态解耦、非阻塞渲染保持不变。
- 阶段03（伴随行为引擎）已接入：Mac 侧新增 `CompanionEngine`，并在 turn 生命周期内触发行为决策与下发动作。
- 本轮保留：不改现有对外协议、串口 ACK 语义和 OpenAI/GPU2 鉴权兼容。

## 2) 文件清单（完整）

### 2.1 K230 侧基础能力（阶段02遗产，持续保留）

- `k230_companion_face.py`
- `k230_agent_serial_display.py`
- `k230_companion_face_demo.py`
- `k230_display_static_test.py`
- `mac_agent_console/tests/test_companion_face_state.py`

### 2.2 阶段03 伴随行为（新接入）

- `mac_agent_console/companion/policy.py`
  - 事件规则、模式策略、抑制原因文案（含 `SUPPRESSION_DETAILS`）。
- `mac_agent_console/companion/state.py`
  - 新增 `last_greeting_at`、`last_celebration_at`；
  - 新增 `greeting_due()`、`celebration_due()`、`_is_in_cooldown()`；
  - 改进时间戳解析兼容 `...Z`。
- `mac_agent_console/companion/engine.py`
  - `process_event()` 增补无效事件抑制与 `suppression_detail`；
  - `no_action` 分支补齐基础状态回填；
  - 已执行事件更新行为戳；
  - `clock` 修正为可调用工厂（避免被误初始化为 float）。
- `mac_agent_console/server.py`
  - turn 快照新增 `companion` 区块；
  - 新增 `_companion_event_id` / `_append_companion_turn_event` / `_send_companion_delivery` / `_apply_companion_event`；
  - `_turn_execute` 补齐 `turn_started/turn_completed/turn_cancelled/turn_failed` 事件分支。
- `mac_agent_console/tests/test_companion_engine.py`（新增）
  - 覆盖 turn_started、冷却检查、非法事件抑制、no_action 同步、重复事件标记。

### 2.3 相关文档

- `README.md`
- `docs/companion-architecture.md`（建议补充本次阶段03接入项）
- `docs/serial-protocol-v2.md`
- `docs/api-v2.md`

## 3) Companion 行为链路（本次关键点）

1. `/api/v1/turns` 创建任务后，`_turn_execute` 被触发。
2. 任务开始立即记录 `turn_started`，并调用 `_send_companion_delivery`。
3. 任务取消/失败/完成时分别记录：
   - `turn_cancelled`（取消分支）
   - `turn_failed`（异常分支：`AppError` 与通用异常）
   - `turn_completed`（模型应答成功）
4. 每次 companion 动作执行后，会把行为快照与串口 delivery 结果写入：
   - `turn_state["companion"]["events"]`
   - `turn_state["companion"]["delivery"]`
5. 串口可达时输出顺序为 `state -> expression -> animation`，并保留 `device_delivery` 日志。

## 4) API 与兼容边界

- 保持兼容：`/api/health`、`/api/generate`、`/api/v1/turns`、`/api/serial/*`。
- 串口仍兼容旧输入：`ping/state/assistant`。
- 新增行为输出依赖现有 `state/assistant` 通道扩展（`expression/animation` 可选），不要求重刷硬件协议栈。

## 5) 测试与验收

- 命令：
  - `python3 -m unittest discover -s mac_agent_console/tests -p 'test_*.py'`
- 结果：
  - `Ran 57 tests, OK`
- 新增的测试：
  - `mac_agent_console/tests/test_companion_engine.py`

## 6) 已知限制与待办

- 伴随行为目前为最小策略层，不改动硬件端行为核心。
- 当前尚未把 companion 事件完整显示到前端管理页（建议下个版本补可视化）。
- 建议下一步补：
  - controller 级别的 turn canceled/failed companion 断言；
  - 前端添加 `companion.delivery/events` 快速排障视图；
  - 与 K230 实机联调 expression/animation 显示行为效果。

## 7) 快速启动与迁移提示

- 如恢复到当前版本继续开发，无需设备即可运行：
  1. `cd /Volumes/MacSSD/02-项目/k230`
  2. `python3 -m unittest discover -s mac_agent_console/tests -p 'test_*.py'`
- 有设备时：
  1. 先运行 CanMV IDE 的串口端脚本（不需要烧录强制）；
  2. mac 端运行现有控制服务；
  3. 在前端窗口下发 turn，确认 `turn` 日志和 K230 表情变化。
