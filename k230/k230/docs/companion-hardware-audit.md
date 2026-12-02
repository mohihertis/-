# K230 伴随智能体项目：硬件与能力审计（阶段02）

更新时间：2026-08-04  
版本：v2（能力确认版）

依据：`handover_k230.md`、`README.md`、`k230_companion_face.py`、`k230_companion_face_demo.py`、`k230_agent_serial_display.py`、`k230_display_static_test.py`、`mac_agent_console` 相关路由与测试。

## 1. 已确认能力（代码可验证）

### 1.1 显示与绘制

- 分辨率固定：**640 × 480**（`SCREEN_WIDTH=640`, `SCREEN_HEIGHT=480`）；
- 驱动链路：`Display.init(Display.ST7701, width=640, height=480, to_ide=False)`；
- 绘制元素：`draw_rectangle`、`draw_circle`、`draw_line`、`draw_string_advanced`；
- 支持中文文本渲染；
- 字幕区和头部状态区与人脸主体已在布局上分离。

### 1.2 本地表情引擎（阶段02结果）

- 已新增：`k230_companion_face.py`；
- 表情参数可由状态驱动，支持非阻塞 tick 更新与动态条件刷新；
- 已实现表现：
  - 系统状态与表现状态分离；
  - 眨眼（随机且非固定）；
  - 小幅眼球偏移；
  - thinking 点状动态；
  - speaking 嘴形占位动画；
  - sleepy 与 sleeping 状态差异；
  - 短周期 happy/confused/wake_up 动画。
- 渲染策略：`render_if_needed()`，仅在内容或动画状态变化时刷屏；静态期间不持续闪烁。

### 1.3 串口交互与兼容

- 继续兼容 `ping/state/assistant`；
- `ping` 回 `pong`，`state/assistant` 回 `ack`（含 `id`）；
- 对非法消息不退出主循环，默认回 `ack(false)`；
- 可选命令支持：`expression`、`animation`、`sleep`、`wake`（保持向后兼容）。

## 2. Mac 端可确认能力

- `POST /api/serial/test`、`/api/serial/send`、`/api/v1/turns`、`/api/health`、`/api/generate` 可确认已实现；
- `mac_agent_console/tests/test_companion_face_state.py` 新增表情引擎纯逻辑测试；
- 串口 ACK 匹配与超时控制链路保持既有实现风格（JSON-Lines，12KB 级别消息上限约束按现状）。  

## 3. 待硬件验证项（继续保留）

- 真机长时运行稳定性（>10 分钟）；
- 长文本、超时与大量消息下的持续内存占用（建议带 `gc.collect` 日志）；
- 摄像头、麦克风、扬声器、按键、触控输入等未接入；
- 图片、音频或二进制流未实现。

## 4. 当前限制与注意

- 仍以文本模型回答显示为主；
- 未实现分块 chunk 协议和媒体数据层；
- 所有动画行为仍以本地视觉回显为目标。

## 5. 阶段性建议

- 硬件侧：先做演示与串口联调，确认睡眠/唤醒与高低频动画行为；
- 平台侧：进入阶段03时，仅新增行为策略层，不要改变已兼容 v1 协议。
