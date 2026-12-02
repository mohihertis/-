# K230 串口协议 v2（兼容 v1）

版本：v1  
更新时间：2026-08-04  

目标：在保持 `ping/state/assistant` 兼容的前提下，加入可靠交付与分块交付能力。

## 1. 传输基础

- 传输方式：串口 JSON-Lines（每条一行 JSON，以 LF 结束）。
- 编码：UTF-8。
- 推荐最大 JSON 行长度：每行 UTF-8 总字节尽量不超过约 2 KB（实现方可进一步调整）。

## 2. v2 消息信封

```json
{
  "v": 2,
  "type": "state",
  "id": "msg_01J4ABC",
  "turn_id": "turn_01J4XYZ",
  "seq": 0,
  "sent_at": "2026-08-04T14:44:00.120+08:00",
  "payload": {
    "state": "thinking",
    "text": "正在思考"
  }
}
```

字段说明：
- `v`：协议版本号；
- `type`：消息类型；
- `id`：全局唯一消息 ID（同一消息重试时保持不变）；
- `turn_id`：任务 ID（建议每次对话一致）；
- `seq`：任务内消息序号；
- `sent_at`：发送时间；
- `payload`：消息内容。

## 3. 保留的 v1 消息（兼容）

- `ping`
- `pong`
- `state`
- `assistant`
- `ack`
- `error`

> 兼容要求：K230 需要继续接收现有 v1 `ping/state/assistant`，v2 实现不能破坏现网设备。

## 4. v2 扩展消息（分块）

### assistant_begin
```json
{
  "type": "assistant_begin",
  "id": "msg_begin",
  "payload": {"total_chunks": 4, "total_chars": 560}
}
```

### assistant_chunk
```json
{
  "type": "assistant_chunk",
  "id": "msg_chunk_0",
  "turn_id": "turn_01J4XYZ",
  "seq": 1,
  "payload": {
    "chunk_index": 0,
    "total_chunks": 4,
    "text": "第一段文本"
  }
}
```

### assistant_end
```json
{
  "type": "assistant_end",
  "id": "msg_end",
  "payload": {"ok": true}
}
```

## 5. ACK 规则

- ACK 使用 `reply_to`（或兼容 `id` 对齐）指向原始消息 ID。  
- 仅当 `reply_to`/ID 匹配且 `ok=true` 才可判定该消息 ACK 成功。  
- 顺序无关时可跳过乱序 ACK，只在匹配对应 `reply_to` 后更新该消息状态。
- 重复 ACK 不应导致错误，按幂等处理。

## 6. 分块与重试

1. 分块按 UTF-8 字节切割，不可切断中文字符中间字节。  
2. 默认单块正文建议不超过 512 字节（含内容长度控制）。  
3. 每块单独等待 ACK。  
4. 每块最多重试 2 次，重试保留同一 `id`。  
5. 任一块重试耗尽仍失败则停止并上报 chunk 层错误。  
6. 所有块 ACK 后才记为交付成功。

## 7. K230 侧推荐行为

1. 维护最近接收消息 ID 缓存，避免重复处理同一消息文本。  
2. 对 `assistant_begin` 清空缓冲；`assistant_end` 后一次性组装显示。  
3. 收到非法 JSON 不退出主循环，记录错误并继续。  
4. 缓冲区长度上限防止内存无限增长。  
5. 发送 ACK 时使用 `reply_to` 回指原始消息 ID。

## 8. 错误与失败态

以下错误应区分并映射到统一错误码：
- `DEVICE_PROTOCOL_ERROR`：协议体缺失/不合规；
- `DEVICE_ACK_TIMEOUT`：等待 ACK 超时；
- `DEVICE_DISCONNECTED`：串口断连；
- `MODEL_*`：由模型层返回。
