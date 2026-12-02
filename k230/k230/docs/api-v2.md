# K230 API v2 设计（兼容优先）

版本：v2  
更新时间：2026-08-04  

目标：新增 `/api/v1`，不移除当前旧 API，旧 API 行为保持兼容。

## 1. 兼容原则

- 旧 API 继续可用：  
  - `POST /api/health`
  - `POST /api/generate`
  - `GET /api/serial/ports`
  - `POST /api/serial/test`
  - `POST /api/serial/send`
- 新 API 分层：`/api/v1/system`、`/api/v1/models`、`/api/v1/devices`、`/api/v1/turns`
- 所有 HTTP 错误统一返回：
  - `ok: false`
  - `error.code`
  - `error.message`
  - `error.retryable`
  - `error.details`
- 敏感字段（如 API Key）不得回写到状态或日志。

## 2. `/api/v1/system`

### GET `/api/v1/system/status`

返回系统与配置状态快照，不泄露密钥。

```json
{
  "ok": true,
  "version": "2.0.0",
  "server_time": "2026-08-04T14:00:00+08:00",
  "model_gateway": {
    "configured": true,
    "provider": "gpu2"
  },
  "device_gateway": {
    "connected": false,
    "device_id": null
  }
}
```

## 3. `/api/v1/models`

### GET `/api/v1/models/providers`

返回可用 provider 配置（不含 API Key）。

已落地响应示例：
```json
{
  "ok": true,
  "providers": [
    {
      "id": "gpu2-default",
      "kind": "gpu2",
      "display_name": "GPU2 MiniCPM-o-4.5",
      "base_url": "gpu2://minicpm-o-4.5",
      "model": "openbmb/MiniCPM-o-4_5"
    },
    {
      "id": "openai-default",
      "kind": "openai_compatible",
      "display_name": "OpenAI Compatible",
      "base_url": "https://api.openai.com/v1",
      "model": "gpt-4o-mini"
    }
  ],
  "selected_provider_id": "gpu2-default"
}
```

### POST `/api/v1/models/check`

请求体：
```json
{"provider_id": "gpu2-default"}
```

返回：
```json
{"ok": true, "provider_id": "...", "model": "...", "latency_ms": 120}
```

当前实现要点：
- `openai-default` 检查需携带 `openai_api_key`（或已设置环境变量）；
- `provider_id` 缺失返回 `400 INVALID_REQUEST`；
- 其余错误返回结构化 `ok:false` 与 `error`（含 `code`、`message`、`retryable`、`details`）。

错误码示例：
- `MODEL_UNAVAILABLE`
- `MODEL_AUTH_FAILED`
- `MODEL_TIMEOUT`

## 4. `/api/v1/devices`

### GET `/api/v1/devices`
返回可发现的串口设备列表。

### POST `/api/v1/devices/connect`
请求体示例：
```json
{"port": "/dev/cu.usbserial-1420", "baudrate": 115200}
```

### POST `/api/v1/devices/{device_id}/ping`
显式握手。

### POST `/api/v1/devices/{device_id}/messages`
用于绕过模型直接发文本测试设备。

### POST `/api/v1/devices/{device_id}/state`
写设备状态（`waiting/listening/thinking/answering/completed/cancelled/model_error/device_error`）。

错误码示例：
- `SERIAL_OPEN_FAILED`
- `DEVICE_HANDSHAKE_FAILED`
- `DEVICE_ACK_TIMEOUT`

## 5. `/api/v1/turns`

### POST `/api/v1/turns`
用于单次对话编排，返回 `202 Accepted`，并给 `turn_id` 与 `events_url`。

请求示例：
```json
{
  "prompt": "介绍今天的天气",
  "provider_id": "gpu2-default",
  "device_id": "k230-j3",
  "generation": {"max_new_tokens": 512, "temperature": 0.3},
  "display": {"send_to_device": true, "page_chars": 160, "chunk_bytes": 512}
}
```

响应示例：
```json
{
  "ok": true,
  "turn_id": "turn_01J4ABCDEF",
  "status": "accepted",
  "events_url": "/api/v1/turns/turn_01J4ABCDEF/events"
}
```

### GET `/api/v1/turns/{turn_id}`
返回 turn 快照（模型文本、设备交付与耗时）：
```json
{
  "turn_id": "turn_01J4ABCDEF",
  "status": "completed",
  "prompt": "...",
  "answer": "...",
  "provider": "gpu2",
  "model": "openbmb/MiniCPM-o-4_5",
  "device_delivery": {
    "requested": true,
    "delivered": true,
    "acked_chunks": 4,
    "total_chunks": 4
  },
  "timing": {"model_ms": 1200, "device_ms": 420, "total_ms": 1620},
  "error": null
}
```

### POST `/api/v1/turns/{turn_id}/cancel`
取消进行中的任务，返回取消结果。

### GET `/api/v1/turns/{turn_id}/events`
使用 SSE 发布事件（`turn.accepted`, `model.started`, `model.completed`, `device.started`, `device.completed`, `turn.completed`, `turn.failed`, `turn.cancelled`, `device.failed` 等），连接建立后持续推送状态与事件，终态后触发关闭；前端仍可回退轮询 `GET /api/v1/turns/{turn_id}` 兜底。

## 6. 旧 API 的兼容策略

- `/api/generate` 已改为同步包装器，内部统一复用 `/api/v1/turns` 执行链路：同一次调用会创建 turn、轮询终态并返回模型文本与设备交付结果。
- 兼容字段约定：
  - `ok`
  - `text`
  - `used_prompt`
  - `elapsed_ms`
  - `delivery`
  - `thinking_delivery`
  - `turn_id`
- `/api/health`、`/api/serial/*` 继续可用，内部调用统一服务层实现。

## 7. 接口版本与兼容说明

- 当前版本先保证旧接口稳定；`/api/v1` 是增量增强，不影响现有启动方式与页面行为。
