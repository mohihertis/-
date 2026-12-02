# K230 AI 表情窗口（阶段02）

目标：在不改协议的前提下，让 K230 的 640×480 屏幕保持“持续、安静、自然”的陪伴表现；同时保留 `ping/state/assistant` 串口控制路径。

## 阶段02新增能力

- 系统状态与表现状态分离（非互斥）：
  - 系统状态：`offline / idle / listening / thinking / speaking / error / sleeping`
  - 表现状态：`neutral / curious / happy / focused / confused / sleepy`
- 状态兼容映射（仍兼容现网消息）：
  - `waiting -> idle`
  - `idle -> idle`
  - `listening -> listening`
  - `thinking -> thinking`
  - `answering -> speaking`
  - `speaking -> speaking`
  - `error -> error`
  - `sleeping -> sleeping`
- 非阻塞动画引擎：
  - 空闲眨眼（低频随机）
  - 微小注视偏移
  - thinking 点状提示
  - speaking 嘴部轻微振动（占位可视化）
  - happy、confused、sleepy、wake/sleep 表现
- 串口协议保持兼容：
  - `ping`、`state`、`assistant` 必须兼容
  - `state` 与 `assistant` 可直接更新画面并 ACK 回执
  - `expression`、`animation`、`sleep`、`wake` 作为可选扩展兼容
- 无重绘浪费：仅在参数变化或动画帧推进时 `render_if_needed` 才刷新显示。

## 文件结构

- `k230_companion_face.py`  
  表情引擎（系统状态、表现状态、字幕、随机行为、非阻塞渲染参数）
- `k230_agent_serial_display.py`  
  串口入口（UART4、JSON-Lines 解析、协议兼容与 ACK）
- `k230_companion_face_demo.py`  
  本地演示脚本（无串口，无 Mac，按时间展示状态）
- `k230_display_static_test.py`  
  LCD 静态链路验证脚本

## CanMV 侧运行方式

### 1）本地演示（推荐先验收）

1. 在 CanMV IDE 打开 `/Volumes/MacSSD/02-项目/k230/k230_companion_face_demo.py`
2. 点击运行，不烧录
3. 观察演示阶段是否顺序进入：
   `startup → idle → blink → curious → focused → thinking → happy → speaking → confused → sleepy → sleeping → wake_up → error → idle`
4. 确认最终进入持续 idle，不出现闪烁崩溃。

### 2）串口联调

1. 在 CanMV IDE 打开并运行 `k230_agent_serial_display.py`
2. 另接 CH342（UART4，115200，8N1）
3. 通过 Mac 控制台发送 `ping/state/assistant` 测试
4. 检查：
   - `pong/ack` 回包是否携带正确 `id`
   - 画面状态与字幕是否变化
   - `sleeping` 到 `idle` 时可被唤醒
   - 未知消息不退出主循环

## 串口协议（兼容层）

- 入站消息（JSON Lines，每行一条）：
  - `{"type":"ping","id":"..."}`
  - `{"type":"state","state":"thinking","text":"...","id":"..."}`
  - `{"type":"assistant","text":"回答内容","id":"..."}`
  - 可选：`expression`、`animation`、`sleep`、`wake`
- 出站：
  - `pong` / `ack`，返回同 `id`

## 本轮验收要点（不做硬件的硬限制）

- 先做桌面测试（见 `mac_agent_console/tests/`）再做 CanMV IDE 验收。
- 通过 CanMV IDE 预期验证：
  - 眨眼不阻塞状态切换；
  - thinking/speaking 有持续动画；
  - sleeping 不执行普通动作；
  - wake_up 能回到 idle；
  - unknown/非法消息无崩溃，依然保留主循环。
- 仅本地表情与动画，本阶段不包含摄像头、麦克风、扬声器、音视频传输。
