# K230 桌面机器人架构（v2）  

版本：v1  
更新时间：2026-08-04  

## 1. 三层职责（必须保持）

### 1.1 远程模型服务层（Model Layer）
职责：仅负责真实推理与模型接口调用，不接触串口硬件。  
能力边界：
- 接收文本 prompt；
- 执行健康检查；
- 返回结构化回答、模型名、耗时等；
- 处理超时、鉴权错误、响应格式错误等。

### 1.2 Mac 控制中枢（Orchestrator Layer）
职责：流程编排与路由网关，不直接操作底层设备协议细节。  
能力边界：
- 托管控制台 HTTP；
- 统一创建 turn_id；
- 管理“thinking -> model -> answering -> 完成/失败”状态；
- 管理日志和任务返回；
- 根据设备能力决定是否下发显示消息；
- 将模型请求与设备交付解耦到专用模块（`ModelProvider`/`DeviceGateway`）。

### 1.3 K230 设备层（Device Layer）
职责：接收来自 Mac 的 JSON-Lines，并完成显示与回 ack。  
能力边界：
- 解析 v1/v2 协议消息；
- 控制状态显示；
- 返回 `ack/pong`；
- 本地持久化不保存模型 Key 或服务配置；
- 错误时返回 `error`，不触发模型重试。

## 2. 现状到目标的阶段性映射

当前已具备：  
- Mac 控制台 + 串口握手 + 回答同步展示（单体实现）；  
- K230 可接受 `ping/state/assistant` 并返回 `pong/ack`。

目标（v2）：
- 建立分层边界模块：`providers`、`transports`、`protocol`、`core`；
- 保持旧 API 不变作为兼容层；
- 新 API 统一走 `/api/v1`；
- turn 流程增加可追踪状态与事件；
- v2 报文（`assistant_begin/chunk/end`）与 v1 兼容并行。

## 3. 关键模块边界（计划）

- `mac_agent_console/config.py`：环境变量与默认配置集中管理（只读）。
- `mac_agent_console/errors.py`：统一错误码、重试标识、错误元数据。
- `mac_agent_console/schemas.py`：请求/响应字段解析与清洗（无第三方模型库）。
- `mac_agent_console/providers/*`：模型适配，GPU2 与 OpenAI 兼容一套接口。
- `mac_agent_console/transports/*`：串口打开、发送、ACK、重试。
- `mac_agent_console/protocol/*`：消息编码解码与兼容性规则。
- `mac_agent_console/core/model_gateway.py`：模型网关，统一访问 provider。
- `mac_agent_console/core/device_gateway.py`：设备网关，统一访问 transport。
- `mac_agent_console/core/turn_orchestrator.py`：turn 编排与状态机（accepted/running/completed/failed/cancelled）。
- `mac_agent_console/core/event_bus.py`：turn 事件发布（为 SSE 准备）。

## 4. 现有组件映射

- 当前路由仍在 `mac_agent_console/server.py`；重构目标为：  
  - 旧路由保留；
  - 旧逻辑包装新核心服务；
  - 逐步剥离 provider/transport/turn 编排。
- 前端入口继续使用 `mac_agent_console/static/index.html + app.js`，先以兼容方式连接旧 API。

## 5. 约束下的运行时行为

1. 任何任务必须有明确 turn_id（即使旧接口暂不暴露完整事件，也要内部可追踪）。
2. 设备交付失败不能清空模型回答；
3. 失败状态要与成功状态分离展示（model_error/device_error）。
4. 未连接设备时，Mac 显示回答依然可行，但设备交付状态应为未交付。
5. 只有成功 ACK 的消息才可判定设备成功。
