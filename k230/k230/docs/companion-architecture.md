# K230 伴随智能体总体架构（阶段02）

更新时间：2026-08-04  
版本：v2（兼容优先）

本架构说明对应当前已落地能力：Mac 侧完成任务编排，K230 侧完成本地表情底座。

## 一、总体架构

- 设备端：K230（CanMV）负责 640×480 显示、串口协议接入和本地陪伴动画；
- 控制端：Mac `mac_agent_console` 负责模型调用、任务状态与串口 ACK/送达；
- 串口：`ping/state/assistant`（v1）为主干，保持不变；
- 兼容扩展：`expression/animation/sleep/wake` 可用于行为注入，不影响既有服务。

## 二、K230 设备层

### 2.1 状态与渲染分层

- 系统状态（`system_state`）：
  - `offline / idle / listening / thinking / speaking / error / sleeping`
- 表现状态（`expression`）：
  - `neutral / curious / happy / focused / confused / sleepy`
- 两者解耦：`system_state` 反映业务阶段，`expression` 反映姿态情绪。

### 2.2 非阻塞动画引擎

由 `k230_companion_face.py` 托管，主要能力：

- 低频随机眨眼；
- 低幅注视偏移；
- thinking/ speaking 的可视动态；
- sleepy/wake 表现；
- 错误/异常回退提示（短时高优先级）；
- `render_if_needed()` 仅在参数变化或动画推进时更新屏幕。

### 2.3 串口入口

由 `k230_agent_serial_display.py` 托管：

- `JSON-Lines` 按行读取；
- 入站：`ping/state/assistant` 与可选扩展；
- 出站：`pong`、`ack`（携带 `id`）；
- `sleeping` 阶段会抑制普通随机动画，支持 `wake` 打断恢复。

## 三、Mac 控制层

- `mac_agent_console/server.py`：
  - `/api/generate`、`/api/v1/turns`、`/api/serial/test` 等保持不变；
  - 任务成功/失败与串口送达状态分离；
  - 支持 GPU2 与 OpenAI 兼容切换。
- 前端页面不变（服务/模型可切换、串口测试、任务日志）。

## 四、当前阶段边界

- 本阶段不新增摄像头/麦克风/扬声器；
- 不引入图片与音频传输协议；
- 不更改现有服务模型映射和端口；
- 不改现有 ACK 语义。

## 五、下一步（阶段03建议）

- 在 Mac 侧构建 Companion Engine（模式/行为策略）；
- 将其输出映射到 `expression`、`animation`、`system_state`；
- 保持串口协议入口与 v1 回执不变，做行为策略与状态联动。
