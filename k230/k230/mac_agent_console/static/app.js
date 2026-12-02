const elements = {
  serverDot: document.querySelector("#serverDot"),
  serverStatus: document.querySelector("#serverStatus"),
  serialDot: document.querySelector("#serialDot"),
  serialStatus: document.querySelector("#serialStatus"),
  promptInput: document.querySelector("#promptInput"),
  sendButton: document.querySelector("#sendButton"),
  cancelTurnButton: document.querySelector("#cancelTurnButton"),
  answerPanel: document.querySelector("#answerPanel"),
  elapsedTime: document.querySelector("#elapsedTime"),
  serverUrl: document.querySelector("#serverUrl"),
  apiKeyInput: document.querySelector("#apiKeyInput"),
  modelNameInput: document.querySelector("#modelNameInput"),
  modelPresetSelect: document.querySelector("#modelPresetSelect"),
  editModelsButton: document.querySelector("#editModelsButton"),
  serverPresetSelect: document.querySelector("#serverPresetSelect"),
  editServerButton: document.querySelector("#editServerButton"),
  serialPort: document.querySelector("#serialPort"),
  baudrate: document.querySelector("#baudrate"),
  healthButton: document.querySelector("#healthButton"),
  refreshPortsButton: document.querySelector("#refreshPortsButton"),
  serialTestButton: document.querySelector("#serialTestButton"),
  clearLogButton: document.querySelector("#clearLogButton"),
  activityLog: document.querySelector("#activityLog"),
  robotFace: document.querySelector("#robotFace"),
  previewState: document.querySelector("#previewState"),
  connectionNote: document.querySelector("#connectionNote"),
  turnId: document.querySelector("#turnId"),
  turnStatus: document.querySelector("#turnStatus"),
  turnElapsed: document.querySelector("#turnElapsed"),
  modelProvider: document.querySelector("#modelProvider"),
  modelNameBadge: document.querySelector("#modelNameBadge"),
  modelStatus: document.querySelector("#modelStatus"),
  modelTime: document.querySelector("#modelTime"),
  modelError: document.querySelector("#modelError"),
  deviceStatus: document.querySelector("#deviceStatus"),
  devicePort: document.querySelector("#devicePort"),
  deviceAck: document.querySelector("#deviceAck"),
  deviceTime: document.querySelector("#deviceTime"),
  deviceError: document.querySelector("#deviceError"),
};

const SERVER_URL_STORAGE_KEY = "k230_agent_console_server_url";
const API_KEY_STORAGE_KEY = "k230_agent_console_api_key";
const MODEL_NAME_STORAGE_KEY = "k230_agent_console_model_name";
const MODEL_PRESETS_STORAGE_KEY = "k230_agent_console_model_presets";
const SERVER_PRESETS_STORAGE_KEY = "k230_agent_console_server_presets";
const MODEL_PRESETS_LIMIT = 20;
const SERVER_PRESETS_LIMIT = 20;

const MODEL_PRESET_DEFAULTS = [
  "gpt-4o-mini",
  "gpt-4.1-mini",
  "deepseek-v3",
];

const SERVER_PRESET_DEFAULTS = [
  "openai://api.openai.com/v1?model=gpt-4o-mini",
];

const TURN_STATUS = {
  IDLE: "idle",
  SUBMITTING: "submitting",
  ACCEPTED: "accepted",
  MODEL_RUNNING: "model_running",
  DEVICE_RUNNING: "device_running",
  COMPLETED: "completed",
  FAILED: "failed",
  CANCELLED: "cancelled",
};

const TURN_TERM_STATES = new Set([
  TURN_STATUS.COMPLETED,
  TURN_STATUS.FAILED,
  TURN_STATUS.CANCELLED,
]);

const TURN_POLL_INTERVAL_MS = 500;
const TURN_TIMEOUT_MS = 120000;
const SSE_STALE_MS = 4500;

function createTurnSession() {
  return {
    id: null,
    status: TURN_STATUS.IDLE,
    deferred: null,
    eventSource: null,
    eventSeen: new Set(),
    pollerActive: false,
    finalized: false,
    pollFallback: false,
    sseReady: false,
    sseWatchdog: null,
    cancelRequested: false,
    canceling: false,
    hasSerialRequest: false,
    serialPort: "",
    serialStarted: null,
    serialDone: false,
    serialAcked: false,
    lastSnapshot: null,
    lastStatusLabel: "",
    lastModelStatusLabel: "",
    lastDeviceStatusLabel: "",
    answerBuffer: "",
    createdAt: 0,
    logs: {
      lastTurnLog: "",
      lastModelLog: "",
      lastDeviceLog: "",
      lastSseLog: "",
    },
  };
}

let activeTurn = createTurnSession();

function sanitizeModelName(value) {
  return String(value || "").trim();
}

function sleepMs(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function loadServerPresets() {
  const fallback = [...SERVER_PRESET_DEFAULTS];
  const raw = localStorage.getItem(SERVER_PRESETS_STORAGE_KEY);
  if (!raw) {
    return fallback;
  }

  try {
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) {
      return fallback;
    }
    const merged = [...SERVER_PRESET_DEFAULTS];
    parsed.forEach((entry) => {
      const serverUrl = sanitizeModelName(entry);
      if (serverUrl && !merged.includes(serverUrl)) {
        merged.push(serverUrl);
      }
    });
    return merged.slice(0, SERVER_PRESETS_LIMIT);
  } catch (error) {
    return fallback;
  }
}

function persistServerPresets(presets) {
  const uniq = [];
  presets.forEach((item) => {
    const serverUrl = sanitizeModelName(item);
    if (!serverUrl) return;
    if (!uniq.includes(serverUrl)) {
      uniq.push(serverUrl);
    }
  });
  const merged = [...SERVER_PRESET_DEFAULTS, ...uniq];
  localStorage.setItem(SERVER_PRESETS_STORAGE_KEY, JSON.stringify(merged.slice(0, SERVER_PRESETS_LIMIT)));
  return merged.slice(0, SERVER_PRESETS_LIMIT);
}

function syncServerPresetSelectFromCurrentConfig(presets) {
  if (!elements.serverPresetSelect) return;

  const currentServerUrl = sanitizeModelName(elements.serverUrl.value);
  elements.serverPresetSelect.replaceChildren();

  const placeholder = new Option("手动填写（非快捷）", "");
  elements.serverPresetSelect.add(placeholder);

  const allServers = currentServerUrl && !presets.includes(currentServerUrl) ? [currentServerUrl, ...presets] : presets;
  allServers.forEach((serverUrl) => {
    const option = new Option(serverUrl, serverUrl);
    option.selected = serverUrl === currentServerUrl;
    elements.serverPresetSelect.add(option);
  });

  if (!currentServerUrl) {
    elements.serverPresetSelect.value = "";
  }
}

function addServerPreset(serverUrl) {
  const cleanedServerUrl = sanitizeModelName(serverUrl);
  if (!cleanedServerUrl) return;

  const presets = loadServerPresets();
  const next = [cleanedServerUrl, ...presets.filter((item) => item !== cleanedServerUrl)];
  const stored = persistServerPresets(next);
  syncServerPresetSelectFromCurrentConfig(stored);
}

function editServerPresets() {
  if (!elements.editServerButton) return;

  const rawList = loadServerPresets();
  const edited = window.prompt(
    "请用换行分隔服务地址（空行会自动忽略，保存后立即生效）：",
    rawList.join("\n")
  );
  if (edited === null) return;

  const next = edited
    .split("\n")
    .map((value) => sanitizeModelName(value))
    .filter(Boolean);
  const stored = persistServerPresets(next);
  syncServerPresetSelectFromCurrentConfig(stored);
}

function loadModelPresets() {
  const fallback = [...MODEL_PRESET_DEFAULTS];
  const raw = localStorage.getItem(MODEL_PRESETS_STORAGE_KEY);
  if (!raw) {
    return fallback;
  }

  try {
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) {
      return fallback;
    }
    const merged = [...MODEL_PRESET_DEFAULTS];
    parsed.forEach((entry) => {
      const model = sanitizeModelName(entry);
      if (model && !merged.includes(model)) {
        merged.push(model);
      }
    });
    return merged.slice(0, MODEL_PRESETS_LIMIT);
  } catch (error) {
    return fallback;
  }
}

function persistModelPresets(presets) {
  const uniq = [];
  presets.forEach((item) => {
    const model = sanitizeModelName(item);
    if (!model) return;
    if (!uniq.includes(model)) {
      uniq.push(model);
    }
  });
  const merged = [...MODEL_PRESET_DEFAULTS, ...uniq];
  localStorage.setItem(MODEL_PRESETS_STORAGE_KEY, JSON.stringify(merged.slice(0, MODEL_PRESETS_LIMIT)));
  return merged.slice(0, MODEL_PRESETS_LIMIT);
}

function syncModelPresetSelectFromCurrentConfig(presets) {
  if (!elements.modelPresetSelect) return;

  const currentModel = sanitizeModelName(elements.modelNameInput.value);
  elements.modelPresetSelect.replaceChildren();

  const placeholder = new Option("手动填写（非快捷）", "");
  elements.modelPresetSelect.add(placeholder);

  const allModels = currentModel && !presets.includes(currentModel) ? [currentModel, ...presets] : presets;
  allModels.forEach((model) => {
    const option = new Option(model, model);
    option.selected = model === currentModel;
    elements.modelPresetSelect.add(option);
  });

  if (!currentModel) {
    elements.modelPresetSelect.value = "";
  }
}

function addModelPreset(modelName) {
  const model = sanitizeModelName(modelName);
  if (!model) return;

  const presets = loadModelPresets();
  const next = [model, ...presets.filter((item) => item !== model)];
  const stored = persistModelPresets(next);
  syncModelPresetSelectFromCurrentConfig(stored);
}

function editModelPresets() {
  if (!elements.editModelsButton) return;

  const rawList = loadModelPresets();
  const edited = window.prompt(
    "请用换行分隔模型名（空行会自动忽略，保存后立即生效）：",
    rawList.join("\n")
  );
  if (edited === null) return;

  const next = edited
    .split("\n")
    .map((line) => sanitizeModelName(line))
    .filter(Boolean);
  const stored = persistModelPresets(next);
  syncModelPresetSelectFromCurrentConfig(stored);
}

function loadSavedConfig() {
  const savedServerUrl = localStorage.getItem(SERVER_URL_STORAGE_KEY);
  const savedApiKey = localStorage.getItem(API_KEY_STORAGE_KEY);
  if (savedServerUrl) {
    elements.serverUrl.value = savedServerUrl;
  }
  if (savedApiKey) {
    elements.apiKeyInput.value = savedApiKey;
  }
  const savedModelName = localStorage.getItem(MODEL_NAME_STORAGE_KEY);
  if (savedModelName) {
    elements.modelNameInput.value = savedModelName;
  }
}

function saveConfig() {
  const serverUrl = elements.serverUrl.value.trim();
  if (serverUrl) {
    localStorage.setItem(SERVER_URL_STORAGE_KEY, serverUrl);
  } else {
    localStorage.removeItem(SERVER_URL_STORAGE_KEY);
  }

  const apiKey = elements.apiKeyInput.value.trim();
  if (apiKey) {
    localStorage.setItem(API_KEY_STORAGE_KEY, apiKey);
  } else {
    localStorage.removeItem(API_KEY_STORAGE_KEY);
  }

  const modelName = elements.modelNameInput.value.trim();
  if (modelName) {
    localStorage.setItem(MODEL_NAME_STORAGE_KEY, modelName);
  } else {
    localStorage.removeItem(MODEL_NAME_STORAGE_KEY);
  }
}

function collectModelConfig() {
  const server_url = elements.serverUrl.value.trim();
  const openai_api_key = elements.apiKeyInput.value.trim();
  const openai_model = elements.modelNameInput.value.trim();
  const payload = { server_url };
  if (openai_api_key) {
    payload.openai_api_key = openai_api_key;
  }
  if (openai_model) {
    payload.openai_model = openai_model;
  }
  return payload;
}

function timestamp() {
  return new Intl.DateTimeFormat("zh-CN", {
    hour12: false,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(new Date()).replaceAll("/", "-");
}

function addLog(message, level = "ok") {
  const item = document.createElement("li");
  const time = document.createElement("time");
  const dot = document.createElement("span");
  const text = document.createElement("span");
  time.textContent = timestamp();
  dot.className = `log-dot ${level === "ok" ? "" : level}`.trim();
  text.textContent = message;
  item.append(time, dot, text);
  elements.activityLog.prepend(item);
  while (elements.activityLog.children.length > 5) {
    elements.activityLog.lastElementChild.remove();
  }
}

function addLogOnce(message, level = "ok", keyPrefix = "") {
  const key = `${keyPrefix}|${level}|${message}`;
  if (activeTurn.logs[keyPrefix] === message) {
    return;
  }
  activeTurn.logs[keyPrefix] = message;
  addLog(message, level);
}

function setStatus(kind, state, text) {
  const dot = kind === "server" ? elements.serverDot : elements.serialDot;
  const label = kind === "server" ? elements.serverStatus : elements.serialStatus;
  dot.className = `status-dot ${state}`;
  label.textContent = text;
}

let robotFaceInstance = null;

function initRobotFace() {
  if (robotFaceInstance) return;
  if (typeof createRobotFace === "undefined") return;
  robotFaceInstance = createRobotFace(elements.robotFace);
  robotFaceInstance.start();
}

function setFace(state, label) {
  elements.robotFace.className = `robot-face ${state}`;
  elements.previewState.textContent = label;
  if (!robotFaceInstance) return;

  // 将前端状态映射到 K230 表情引擎参数
  const map = {
    idle:       { state: "idle",       expression: "neutral"  },
    thinking:   { state: "thinking",   expression: "focused"  },
    answering:  { state: "speaking",   expression: "focused"  },
    error:      { state: "error",      expression: "neutral"  },
    sleeping:   { state: "sleeping",   expression: "sleepy"   },
  };
  const cfg = map[state] || map.idle;
  robotFaceInstance.setState({ state: cfg.state, expression: cfg.expression });

  // 状态切换时触发对应动画
  if (state === "thinking") {
    robotFaceInstance.setAnimation("confused");
  } else if (state === "answering") {
    robotFaceInstance.setAnimation("happy");
  }
}

function turnIsTerminal(status) {
  return TURN_TERM_STATES.has(status);
}

function uiStatusFromBackend(status) {
  if (status === TURN_STATUS.ACCEPTED || status === TURN_STATUS.MODEL_RUNNING) {
    return "处理中";
  }
  if (status === TURN_STATUS.DEVICE_RUNNING) {
    return "正在下发";
  }
  if (status === TURN_STATUS.COMPLETED) {
    return "已完成";
  }
  if (status === TURN_STATUS.FAILED) {
    return "失败";
  }
  if (status === TURN_STATUS.CANCELLED) {
    return "已取消";
  }
  if (status === TURN_STATUS.SUBMITTING) {
    return "提交中";
  }
  return "待发送";
}

function msToReadable(ms) {
  if (ms === null || ms === undefined || Number.isNaN(Number(ms)) || Number(ms) <= 0) {
    return "-";
  }
  return `${(Number(ms) / 1000).toFixed(1)} 秒`;
}

function safeStr(value, fallback = "-") {
  if (value === null || value === undefined || value === "") {
    return fallback;
  }
  return String(value);
}

function safeBool(value) {
  return value ? "是" : "否";
}

function setTurnCards(state, source = "") {
  const hasTurn = !!state;
  if (!hasTurn) {
    elements.turnId.textContent = "未开始";
    elements.turnStatus.textContent = "就绪";
    elements.turnElapsed.textContent = "-";
    elements.modelProvider.textContent = "未配置";
    elements.modelNameBadge.textContent = "未配置";
    elements.modelStatus.textContent = "等待";
    elements.modelTime.textContent = "-";
    elements.modelError.textContent = "-";
    elements.deviceStatus.textContent = "未请求";
    elements.devicePort.textContent = "未设置";
    elements.deviceAck.textContent = "-";
    elements.deviceTime.textContent = "-";
    elements.deviceError.textContent = "-";
    return;
  }

  const status = state.status || TURN_STATUS.IDLE;
  const provider = state.provider || state.requested_provider || "未配置";
  const modelName = state.model || "-";
  const modelMs = msToReadable(state.model_ms);
  const totalMs = msToReadable(state.total_ms);
  const deviceMs = msToReadable(state.device_ms);

  const hasModelAnswer = state.answer !== null && state.answer !== undefined;
  const requestedSerial = Boolean((state.device && state.device.send_to_device) || (state.device_delivery && state.device_delivery.requested));
  const port = safeStr(state.device?.serial_port || state.device_delivery?.serial_port || state.serial_port || "", "未设置");

  let modelStatusText = "等待";
  if (status === TURN_STATUS.ACCEPTED || status === TURN_STATUS.SUBMITTING) {
    modelStatusText = "等待";
  } else if (status === TURN_STATUS.MODEL_RUNNING) {
    modelStatusText = "调用中";
  } else if (status === TURN_STATUS.DEVICE_RUNNING) {
    modelStatusText = hasModelAnswer ? "成功" : "调用中";
  } else if (status === TURN_STATUS.COMPLETED) {
    modelStatusText = hasModelAnswer ? "成功" : "未执行";
  } else if (status === TURN_STATUS.FAILED) {
    modelStatusText = "失败";
  } else if (status === TURN_STATUS.CANCELLED) {
    modelStatusText = "已取消";
  }

  let deviceStatusText = requestedSerial ? "下发中" : "未请求";
  const devicePayload = state.device_delivery || {};
  if (!requestedSerial) {
    deviceStatusText = "未请求";
  } else if (!activeTurn.id) {
    deviceStatusText = "未请求";
  } else if (status === TURN_STATUS.FAILED || status === TURN_STATUS.CANCELLED) {
    if (hasModelAnswer) {
      deviceStatusText = "未执行";
    } else {
      deviceStatusText = "未执行";
    }
  } else if (status === TURN_STATUS.DEVICE_RUNNING) {
    deviceStatusText = "下发中";
  } else if (status === TURN_STATUS.COMPLETED) {
    if (devicePayload.acked) {
      deviceStatusText = "ACK 成功";
    } else if (devicePayload.delivered) {
      deviceStatusText = "下发失败";
    } else {
      deviceStatusText = "未发送";
    }
  } else if (status === TURN_STATUS.MODEL_RUNNING) {
    deviceStatusText = "等待模型完成";
  }

  const deviceErrorText = devicePayload.error || "-";
  const modelErrorText = (status === TURN_STATUS.FAILED || status === TURN_STATUS.CANCELLED) ? safeStr(state.error?.message, "-") : "-";

  const turnStatusLabel = uiStatusFromBackend(status);
  const changedModelLog = modelStatusText !== activeTurn.logs.lastModelStatus;
  const changedDeviceLog = deviceStatusText !== activeTurn.logs.lastDeviceStatus;

  elements.turnId.textContent = state.turn_id || "-";
  elements.turnStatus.textContent = turnStatusLabel;
  elements.turnElapsed.textContent = totalMs;
  elements.modelProvider.textContent = provider;
  elements.modelNameBadge.textContent = modelName;
  elements.modelStatus.textContent = modelStatusText;
  elements.modelTime.textContent = modelMs;
  elements.modelError.textContent = modelErrorText;
  elements.deviceStatus.textContent = deviceStatusText;
  elements.devicePort.textContent = port;
  elements.deviceAck.textContent = requestedSerial ? safeBool(devicePayload.acked) : "-";
  elements.deviceTime.textContent = requestedSerial ? deviceMs : "-";
  elements.deviceError.textContent = requestedSerial ? deviceErrorText : "-";

  if (changedModelLog && modelStatusText) {
    if (status === TURN_STATUS.FAILED) {
      addLogOnce(`模型状态：${modelStatusText}`, "warn", "model");
    }
  }
  if (changedDeviceLog && deviceStatusText) {
    if (status === TURN_STATUS.FAILED || requestedSerial) {
      addLogOnce(`K230下发：${deviceStatusText}`, "warn", "device");
    }
  }

  activeTurn.logs.lastModelStatus = modelStatusText;
  activeTurn.logs.lastDeviceStatus = deviceStatusText;
  activeTurn.logs.lastTurnLog = turnStatusLabel;
}

function setActionButtons(turnStatus) {
  const running = !turnIsTerminal(turnStatus) && ![TURN_STATUS.IDLE, TURN_STATUS.SUBMITTING].includes(turnStatus);
  elements.sendButton.disabled = turnStatus !== TURN_STATUS.IDLE;
  elements.cancelTurnButton.disabled = !running || activeTurn.canceling;
  if (activeTurn.canceling) {
    elements.cancelTurnButton.textContent = "正在取消";
  } else {
    elements.cancelTurnButton.textContent = "取消任务";
  }
}

function refreshTurnUi(state, source = "") {
  const status = state?.status || activeTurn.status;
  if (state && state.turn_id) {
    activeTurn.lastSnapshot = state;
  }

  setTurnCards(state, source);

  if (state && typeof state.answer === "string") {
    if (state.answer.trim().length > 0 || state.status !== TURN_STATUS.MODEL_RUNNING) {
      activeTurn.answerBuffer = state.answer;
      elements.answerPanel.className = "answer-panel";
      elements.answerPanel.textContent = state.answer || "未返回回答文本";
    }
  }

  if (status) {
    elements.elapsedTime.textContent = msToReadable(state?.total_ms);
    elements.turnStatus.textContent = uiStatusFromBackend(status);
    if (status === TURN_STATUS.COMPLETED) {
      setStatus("server", "ok", "任务已完成");
      if (state?.device_delivery?.delivered) {
        setStatus("serial", "ok", "K230 已下发");
      }
      setFace(state?.answer ? "answering" : "idle", state?.answer ? "回答完成" : "等待重试");
      addLogOnce("任务已完成", "ok", "final");
    } else if (status === TURN_STATUS.FAILED) {
      setStatus("server", "error", "处理失败");
      setStatus("serial", "error", "发送失败");
      if (!activeTurn.canceling) {
        setFace("idle", "等待重试");
      }
      addLogOnce(`任务失败：${safeStr(state?.error?.message, "未知错误")}`, "error", "final");
    } else if (status === TURN_STATUS.CANCELLED) {
      setStatus("server", "warn", "已取消");
      setStatus("serial", "", "未完成");
      setFace("idle", "已取消");
      addLogOnce("任务已取消", "warn", "final");
    } else if (status === TURN_STATUS.ACCEPTED || status === TURN_STATUS.MODEL_RUNNING || status === TURN_STATUS.DEVICE_RUNNING) {
      setStatus("server", "busy", "生成中");
      if (status === TURN_STATUS.MODEL_RUNNING) {
        setFace("thinking", "正在思考");
      }
      if (status === TURN_STATUS.DEVICE_RUNNING) {
        setFace("answering", "下发中");
      }
    }
  }

  setActionButtons(status || activeTurn.status);

  const currentTurn = state?.turn_id || activeTurn.id;
  if (currentTurn) {
    const changed = activeTurn.logs.lastTurnLog !== uiStatusFromBackend(status);
    if (changed && source && source !== "poll") {
      addLogOnce(`任务状态：${uiStatusFromBackend(status)}`, "ok", "status");
    }
  }
}

function resetTurnUi() {
  elements.answerPanel.className = "answer-panel";
  elements.answerPanel.textContent = "发送问题后，服务器的真实回答会显示在这里，并同步到 K230 屏幕。";
  elements.elapsedTime.textContent = "";
  setTurnCards(null);
  setActionButtons(TURN_STATUS.IDLE);
  setStatus("server", "", "检查中");
  setStatus("serial", "", "未检测");
  setFace("idle", "等待问题");
}

function createDeferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function isTurnActive(turnId) {
  return activeTurn.id === turnId && activeTurn.id !== null;
}

function clearSseWatchdog() {
  if (activeTurn.sseWatchdog) {
    clearTimeout(activeTurn.sseWatchdog);
    activeTurn.sseWatchdog = null;
  }
}

function armSseWatchdog(turnId, reason) {
  clearSseWatchdog();
  activeTurn.sseWatchdog = setTimeout(() => {
    if (!isTurnActive(turnId) || activeTurn.finalized || turnIsTerminal(activeTurn.status)) {
      return;
    }
    addLog(`实时事件无更新，切换到轮询（${reason}）`, "warn");
    if (!activeTurn.pollFallback) {
      startPollingFallback(turnId, "sse-stall");
    }
  }, SSE_STALE_MS);
}

function closeTurnEventSource(reason = "") {
  if (activeTurn.eventSource) {
    try {
      activeTurn.eventSource.close();
    } catch (_err) {
      // no-op
    }
  }
  activeTurn.eventSource = null;
  activeTurn.sseReady = false;
  clearSseWatchdog();
  if (reason && !activeTurn.finalized) {
    activeTurn.logs.lastSseLog = reason;
  }
}

function applyTurnEventKey(evt) {
  if (!evt || typeof evt !== "object") {
    return null;
  }
  return `${evt.type || ""}|${evt.time || ""}|${JSON.stringify(evt.payload || {})}`;
}

function processSseTurnEvent(turnId, raw, eventName = "turn.event") {
  if (!isTurnActive(turnId)) {
    return;
  }

  let payload;
  try {
    payload = JSON.parse(raw);
  } catch (_error) {
    addLogOnce("SSE 事件 JSON 解析失败，已忽略", "warn", "sse-parse");
    return;
  }

  if (eventName === "turn.status") {
    const eventTurnId = payload.turn_id;
    if (eventTurnId && eventTurnId !== turnId) {
      return;
    }
    const status = sanitizeModelName(payload.status);
    if (status) {
      activeTurn.status = status;
      refreshTurnUi({ ...activeTurn.lastSnapshot, status }, "sse");
      if (turnIsTerminal(status)) {
        void finalizeTurn(turnId, status === TURN_STATUS.CANCELLED ? "turn.cancelled" : "turn.status");
      }
    }
    return;
  }

  if (!payload || !payload.type || !payload.type.startsWith("turn") && !payload.type.startsWith("model") && !payload.type.startsWith("device")) {
    addLogOnce(`未知 turn.event: ${JSON.stringify(payload)}`, "warn", "sse-unknown");
    return;
  }

  const key = applyTurnEventKey(payload);
  if (key && activeTurn.eventSeen.has(key)) {
    return;
  }
  if (key) {
    activeTurn.eventSeen.add(key);
  }

  if (payload.type === "model.started") {
    activeTurn.status = TURN_STATUS.MODEL_RUNNING;
    activeTurn.logs.lastModelStatus = "调用中";
    addLogOnce("模型开始推理", "ok", "event-model-start");
  } else if (payload.type === "model.completed") {
    if (payload.payload && payload.payload.model) {
      activeTurn.lastSnapshot = {
        ...activeTurn.lastSnapshot,
        model: payload.payload.model,
      };
    }
    activeTurn.status = turnIsTerminal(activeTurn.status) ? activeTurn.status : TURN_STATUS.DEVICE_RUNNING;
    addLogOnce("模型推理完成", "ok", "event-model-complete");
  } else if (payload.type === "model.delta") {
    const delta = sanitizeModelName(payload.payload?.text);
    if (delta && !activeTurn.canceling) {
      activeTurn.answerBuffer = `${activeTurn.answerBuffer}${delta}`;
      elements.answerPanel.textContent = activeTurn.answerBuffer;
    }
  } else if (payload.type === "device.started") {
    activeTurn.status = TURN_STATUS.DEVICE_RUNNING;
    addLogOnce("开始下发到 K230", "ok", "event-device-start");
  } else if (payload.type === "device.completed") {
    const delivered = Boolean(payload.payload?.delivered);
    const acked = Boolean(payload.payload?.acked);
    activeTurn.serialDone = delivered;
    activeTurn.serialAcked = acked;
    if (turnIsTerminal(activeTurn.status) === false) {
      activeTurn.status = TURN_STATUS.COMPLETED;
    }
    addLogOnce(`K230 下发完成：${acked ? "ACK 成功" : "未确认 ACK"}`, acked ? "ok" : "warn", "event-device-complete");
  } else if (payload.type === "device.failed") {
    activeTurn.serialDone = false;
    activeTurn.serialAcked = false;
    addLogOnce(`K230 下发失败：${safeStr(payload.payload?.error, "未知")}`, "warn", "event-device-failed");
  } else if (payload.type === "turn.accepted") {
    activeTurn.status = TURN_STATUS.ACCEPTED;
  } else if (payload.type === "turn.cancelled") {
    activeTurn.status = TURN_STATUS.CANCELLED;
    void finalizeTurn(turnId, "turn.cancelled");
    return;
  } else if (payload.type === "turn.failed") {
    activeTurn.status = TURN_STATUS.FAILED;
    if (payload.payload) {
      activeTurn.lastSnapshot = {
        ...activeTurn.lastSnapshot,
        error: { ...activeTurn.lastSnapshot?.error, ...payload.payload },
      };
    }
    void finalizeTurn(turnId, "turn.failed");
    return;
  } else if (payload.type === "turn.completed") {
    activeTurn.status = TURN_STATUS.COMPLETED;
    void finalizeTurn(turnId, "turn.completed");
    return;
  } else {
    addLogOnce(`未识别事件：${payload.type}`, "warn", "event-unknown-type");
    return;
  }

  armSseWatchdog(turnId, payload.type);
  refreshTurnUi(activeTurn.lastSnapshot || { status: activeTurn.status, device_delivery: {} }, "sse");
}

function startTurnEventStream(turnId) {
  if (!window.EventSource) {
    addLog("当前浏览器不支持 EventSource，准备回退轮询", "warn");
    return false;
  }

  if (activeTurn.eventSource) {
    closeTurnEventSource("new-turn");
  }

  try {
    const source = new EventSource(`/api/v1/turns/${encodeURIComponent(turnId)}/events`);
    activeTurn.eventSource = source;
    activeTurn.eventSeen.clear();
    activeTurn.sseReady = true;
    addLog("SSE 连接已建立，进入事件驱动监控", "ok");
    armSseWatchdog(turnId, "初始连接");

    source.addEventListener("open", () => {
      if (!isTurnActive(turnId)) {
        return;
      }
      addLogOnce("SSE 已连接", "ok", "sse-open");
      armSseWatchdog(turnId, "open");
    });

    source.addEventListener("turn.event", (evt) => {
      if (!isTurnActive(turnId)) {
        return;
      }
      armSseWatchdog(turnId, "turn.event");
      processSseTurnEvent(turnId, evt.data, "turn.event");
    });

    source.addEventListener("turn.status", (evt) => {
      if (!isTurnActive(turnId)) {
        return;
      }
      armSseWatchdog(turnId, "turn.status");
      processSseTurnEvent(turnId, evt.data, "turn.status");
    });

    source.addEventListener("error", (evt) => {
      if (!isTurnActive(turnId) || activeTurn.finalized) {
        return;
      }

      const readyState = evt.currentTarget?.readyState;
      const isClosed = readyState === EventSource.CLOSED;
      const isOpen = readyState === EventSource.OPEN;
      if (isClosed || !isOpen) {
        closeTurnEventSource("error");
        startPollingFallback(turnId, "SSE异常");
      }
    });

    return true;
  } catch (_error) {
    addLog("SSE 初始化失败，准备回退轮询", "warn");
    return false;
  }
}

function startPollingFallback(turnId, reason = "") {
  if (!isTurnActive(turnId) || activeTurn.finalized || activeTurn.pollFallback) {
    return;
  }

  activeTurn.pollFallback = true;
  if (reason) {
    addLogOnce(`实时事件不可用，已切换轮询（${reason}）`, "warn", "poll-fallback");
  }

  closeTurnEventSource("fallback-start");

  const monitor = async () => {
    try {
      const finalState = await waitTurnCompletion(turnId);
      await finalizeTurn(turnId, "polling", finalState);
    } catch (error) {
      if (!activeTurn.finalized && isTurnActive(turnId)) {
        addLog(`轮询失败：${error.message}`, "error");
        finalizeTurn(turnId, "poll-failed", {
          turn_id: turnId,
          status: TURN_STATUS.FAILED,
          error: {
            code: "POLL_FAILED",
            message: error.message,
            retryable: false,
          },
        });
      }
    }
  };

  monitor().catch(() => {
    // 上层逻辑已处理
  });
}

async function waitTurnCompletion(turnId) {
  const startedAt = Date.now();
  while (Date.now() - startedAt < TURN_TIMEOUT_MS) {
    if (!isTurnActive(turnId) || activeTurn.finalized) {
      return activeTurn.lastSnapshot || { turn_id: turnId, status: TURN_STATUS.CANCELLED };
    }

    const snapshot = await apiGet(`/api/v1/turns/${encodeURIComponent(turnId)}`);
    if (!activeTurn.finalized) {
      const merged = {
        ...snapshot,
        status: snapshot.status || activeTurn.status,
      };
      if (activeTurn.id !== turnId) {
        return merged;
      }
      activeTurn.lastSnapshot = merged;
      refreshTurnUi(merged, "poll");
      activeTurn.status = merged.status;
      if (turnIsTerminal(merged.status)) {
        return merged;
      }
    }
    await sleepMs(TURN_POLL_INTERVAL_MS);
  }
  throw new Error("任务超时未返回");
}

async function finalizeTurn(turnId, reason = "", state = null) {
  if (!isTurnActive(turnId) || activeTurn.finalized) {
    return;
  }
  activeTurn.finalized = true;
  activeTurn.pollFallback = true;
  closeTurnEventSource(reason);
  activeTurn.canceling = false;
  activeTurn.cancelRequested = false;
  const turnDeferred = activeTurn.deferred;

  let finalState = state;
  if (!finalState) {
    try {
      finalState = await apiGet(`/api/v1/turns/${encodeURIComponent(turnId)}`);
    } catch (_err) {
      finalState = {
        turn_id: turnId,
        status: activeTurn.status || TURN_STATUS.FAILED,
        error: {
          message: "未能查询任务最终结果",
        },
      };
    }
  }

  if (!finalState || finalState.turn_id !== turnId) {
    finalState = {
      ...finalState,
      turn_id: turnId,
    };
  }

  if (!finalState.answer) {
    finalState.answer = activeTurn.answerBuffer || finalState.answer || "";
  }

  const finalStatus = finalState.status || activeTurn.status;
  activeTurn.status = finalStatus;
  if (finalState) {
    activeTurn.lastSnapshot = finalState;
  }

  refreshTurnUi(finalState, reason);

  if (finalStatus === TURN_STATUS.COMPLETED) {
    if (finalState.device_delivery?.requested && finalState.device_delivery?.delivered) {
      addLog(`任务完成，模型回答已发送到 K230（${finalState.device_delivery.bytes || 0} 字节）`, "ok");
    } else if (!finalState.device_delivery?.requested) {
      addLog("任务完成，未请求 K230 下发", "warn");
    } else {
      addLog("任务完成，但 K230 下发未成功确认", "warn");
    }
  } else if (finalStatus === TURN_STATUS.FAILED) {
    const message = finalState.error?.message || "任务执行失败";
    addLog(`任务失败：${message}`, "error");
  } else if (finalStatus === TURN_STATUS.CANCELLED) {
    addLog("任务已取消", "warn");
  }

  setActionButtons(turnIsTerminal(finalStatus) ? TURN_STATUS.IDLE : finalStatus);
  if (turnIsTerminal(finalStatus)) {
    activeTurn.id = null;
    activeTurn.hasSerialRequest = false;
  }

  if (turnDeferred) {
    turnDeferred.resolve(finalState);
    activeTurn.deferred = null;
  }
}

function startTurnSession(prompt) {
  closeTurnEventSource("session-reset");
  activeTurn = createTurnSession();
  activeTurn.createdAt = Date.now();
  activeTurn.answerBuffer = "";
  activeTurn.status = TURN_STATUS.SUBMITTING;
  activeTurn.deferred = createDeferred();
  activeTurn.hasSerialRequest = Boolean(elements.serialPort.value);
  activeTurn.serialPort = sanitizeModelName(elements.serialPort.value);
  activeTurn.logs.lastModelStatus = "";
  activeTurn.logs.lastDeviceStatus = "";
  activeTurn.logs.lastTurnLog = "";
  activeTurn.logs.lastSseLog = "";
  activeTurn.logs.lastModelStatus = "";
  activeTurn.logs.lastDeviceStatus = "";

  elements.answerPanel.className = "answer-panel thinking";
  elements.answerPanel.textContent = "服务器大模型正在生成回答…";
  elements.elapsedTime.textContent = "";
  setStatus("server", "busy", "提交中");
  setStatus("serial", activeTurn.hasSerialRequest ? "busy" : "", activeTurn.hasSerialRequest ? "待发送" : "未检测");
  setActionButtons(TURN_STATUS.SUBMITTING);
  setFace("thinking", "已提交，等待模型");

  elements.turnId.textContent = "处理中";
  elements.turnStatus.textContent = uiStatusFromBackend(TURN_STATUS.SUBMITTING);
  elements.turnElapsed.textContent = "-";

  addLog(`已提交问题（当前 turn 监控：${prompt.slice(0, 20)}${prompt.length > 20 ? "…" : ""}）`, "ok");
}

async function api(path, payload) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const result = await response.json();
  if (!response.ok || result.ok === false) {
    const message = result.error?.message || result.message || result.error || `请求失败：${response.status}`;
    throw new Error(typeof message === "string" ? message : JSON.stringify(message));
  }
  return result;
}

async function apiGet(path) {
  const response = await fetch(path, { method: "GET", cache: "no-store" });
  const result = await response.json();
  if (!response.ok || result.ok === false) {
    throw new Error(result.error?.message || `请求失败：${response.status}`);
  }
  return result;
}

function getCurrentTurnPayload(prompt) {
  return {
    ...collectModelConfig(),
    prompt,
    serial_port: elements.serialPort.value,
    baudrate: Number(elements.baudrate.value),
    generation: {
      max_new_tokens: 256,
    },
    display: {
      send_to_device: Boolean(elements.serialPort.value),
    },
  };
}

async function generateAnswer() {
  const prompt = elements.promptInput.value.trim();
  if (!prompt) {
    elements.promptInput.focus();
    addLog("请输入问题", "warn");
    return;
  }

  if (activeTurn.id && !turnIsTerminal(activeTurn.status)) {
    addLog("当前有任务进行中，先取消或等待结束", "warn");
    return;
  }

  startTurnSession(prompt);

  try {
    const created = await api("/api/v1/turns", getCurrentTurnPayload(prompt));
    const turnId = created.turn_id;
    activeTurn.id = turnId;
    activeTurn.status = created.status || TURN_STATUS.ACCEPTED;
    activeTurn.logs.lastModelStatus = "";
    activeTurn.logs.lastDeviceStatus = "";
    activeTurn.hasSerialRequest = Boolean(elements.serialPort.value);
    activeTurn.serialPort = sanitizeModelName(elements.serialPort.value);
    addLog(`任务创建成功：${turnId}`, "ok");
    elements.turnId.textContent = turnId;
    setTurnCards({ ...activeTurn.lastSnapshot, turn_id: turnId, status: activeTurn.status }, "submit");

    const useSse = startTurnEventStream(turnId);
    if (!useSse) {
      startPollingFallback(turnId, "SSE未启用");
    }

    const finalState = await activeTurn.deferred.promise;
    if (finalState?.status === TURN_STATUS.COMPLETED) {
      elements.answerPanel.className = "answer-panel";
      if (finalState.answer) {
        activeTurn.answerBuffer = finalState.answer;
        elements.answerPanel.textContent = finalState.answer;
      } else {
        elements.answerPanel.textContent = "未返回回答文本";
      }
    } else if (finalState?.status === TURN_STATUS.CANCELLED) {
      elements.answerPanel.className = "answer-panel";
      elements.answerPanel.textContent = activeTurn.answerBuffer || "任务已取消";
    }
    elements.elapsedTime.textContent = msToReadable(finalState?.total_ms);

    addLog(`任务结束：${uiStatusFromBackend(finalState?.status || activeTurn.status)}`, "ok");
  } catch (error) {
    activeTurn.finalized = true;
    activeTurn.id = null;
    activeTurn.status = TURN_STATUS.FAILED;
    const pendingTurnDeferred = activeTurn.deferred;
    activeTurn.deferred = null;
    elements.answerPanel.className = "answer-panel";
    elements.answerPanel.textContent = `调用失败：${error.message}`;
    setFace("idle", "等待重试");
    setStatus("server", "error", "调用失败");
    setStatus("serial", "error", "未下发");
    setActionButtons(TURN_STATUS.IDLE);
    refreshTurnUi({
      turn_id: "",
      status: TURN_STATUS.FAILED,
      error: {
        message: error.message,
      },
      device_delivery: {},
    }, "error");
    addLog(`生成失败：${error.message}`, "error");
    if (pendingTurnDeferred) {
      pendingTurnDeferred.reject(error);
      activeTurn.deferred = null;
    }
  } finally {
    if (!activeTurn.finalized && activeTurn.id) {
      startPollingFallback(activeTurn.id, "错误兜底");
    } else if (!activeTurn.id) {
      setActionButtons(TURN_STATUS.IDLE);
    }
  }
}

async function cancelCurrentTurn() {
  if (
    !activeTurn.id ||
    activeTurn.finalized ||
    turnIsTerminal(activeTurn.status) ||
    activeTurn.status === TURN_STATUS.IDLE
  ) {
    addLog("当前暂无可取消任务", "warn");
    return;
  }

  if (activeTurn.cancelRequested) {
    addLog("取消请求已提交，等待结果", "warn");
    return;
  }

  activeTurn.cancelRequested = true;
  activeTurn.canceling = true;
  setActionButtons(activeTurn.status);
  addLog("已发起取消", "ok");

  try {
    await api(`/api/v1/turns/${encodeURIComponent(activeTurn.id)}/cancel`, {});
    addLog("取消请求已提交，等待任务终态", "ok");

    if (activeTurn.id && !turnIsTerminal(activeTurn.status)) {
      startPollingFallback(activeTurn.id, "取消后等待终态");
    }
  } catch (error) {
    activeTurn.cancelRequested = false;
    activeTurn.canceling = false;
    setActionButtons(activeTurn.status);
    addLog(`取消失败：${error.message}`, "error");
  }
}

async function refreshPorts({ log = true } = {}) {
  elements.refreshPortsButton.disabled = true;
  try {
    const response = await fetch("/api/serial/ports", { cache: "no-store" });
    const result = await response.json();
    elements.serialPort.replaceChildren();
    if (!result.ports.length) {
      const option = new Option("未检测到 CH342 串口", "");
      elements.serialPort.add(option);
      setStatus("serial", "", "未检测");
      elements.connectionNote.textContent = "请用第二根可传数据的 Type-C 线连接板上 J3（CH342）接口；J2 继续留给 CanMV IDE。";
      if (log) addLog("未检测到 CH342 串口，请连接 J3 Type-C 数据线", "warn");
      return;
    }
    result.ports.forEach((port) => {
      const option = new Option(`${port.label} · ${port.path}`, port.path);
      option.selected = port.recommended;
      elements.serialPort.add(option);
    });
    setStatus("serial", "busy", "待测试");
    elements.connectionNote.textContent = "已检测到 CH342；点击“测试”确认当前选择的是 UART4 通道。";
    if (log) addLog(`检测到 ${result.ports.length} 个 CH342 串口`, "ok");
  } catch (error) {
    setStatus("serial", "error", "扫描失败");
    if (log) addLog(`串口扫描失败：${error.message}`, "error");
  } finally {
    elements.refreshPortsButton.disabled = false;
  }
}

async function checkHealth({ log = true } = {}) {
  setStatus("server", "busy", "检查中");
  elements.healthButton.disabled = true;
  try {
    const payload = collectModelConfig();
    const result = await api("/api/health", payload);
    setStatus("server", "ok", "已连接");
    if (log) {
      const configuredModel = payload.openai_model;
      const configuredServer = payload.server_url;
      const modelHint = result.health.model || configuredModel || "模型已加载";
      let sourceHint = "模型已加载";
      if (Number.isInteger(result.health.gpu_index)) {
        sourceHint = `GPU${result.health.gpu_index}`;
      } else if (result.health.provider === "OpenAI v1") {
        sourceHint = "OpenAI";
      } else if (Number.isInteger(result.health.cuda_count)) {
        sourceHint = `CUDA ${result.health.cuda_count} 张`;
      }
      addLog(`健康检查通过：${sourceHint} · ${modelHint}`, "ok");

      if (modelHint && modelHint !== "模型已加载") {
        addModelPreset(modelHint);
      } else if (configuredModel) {
        addModelPreset(configuredModel);
      }
      addServerPreset(configuredServer);
    }
    return true;
  } catch (error) {
    setStatus("server", "error", "不可用");
    if (log) addLog(`健康检查失败：${error.message}`, "error");
    return false;
  } finally {
    elements.healthButton.disabled = false;
  }
}

async function testSerial() {
  if (!elements.serialPort.value) {
    addLog("没有可测试的 CH342 串口", "warn");
    return;
  }
  setStatus("serial", "busy", "测试中");
  elements.serialTestButton.disabled = true;
  try {
    const result = await api("/api/serial/test", {
      serial_port: elements.serialPort.value,
      baudrate: Number(elements.baudrate.value),
    });
    setStatus("serial", "ok", "已连接");
    addLog(`K230 串口握手成功：${result.delivery.port}`, "ok");
  } catch (error) {
    setStatus("serial", "error", "测试失败");
    addLog(`K230 串口测试失败：${error.message}`, "error");
  } finally {
    elements.serialTestButton.disabled = false;
  }
}

function handleWindowUnload() {
  closeTurnEventSource("unload");
}

elements.sendButton.addEventListener("click", generateAnswer);
elements.cancelTurnButton.addEventListener("click", cancelCurrentTurn);
elements.healthButton.addEventListener("click", () => checkHealth());
elements.refreshPortsButton.addEventListener("click", () => refreshPorts());
elements.serialTestButton.addEventListener("click", testSerial);
elements.clearLogButton.addEventListener("click", () => elements.activityLog.replaceChildren());
elements.promptInput.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
    event.preventDefault();
    generateAnswer();
  }
});
elements.serverUrl.addEventListener("change", () => {
  saveConfig();
  syncServerPresetSelectFromCurrentConfig(loadServerPresets());
});
elements.apiKeyInput.addEventListener("change", saveConfig);
elements.modelNameInput.addEventListener("change", () => {
  saveConfig();
  syncModelPresetSelectFromCurrentConfig(loadModelPresets());
});
elements.serverPresetSelect?.addEventListener("change", () => {
  const selectedServer = sanitizeModelName(elements.serverPresetSelect.value);
  elements.serverUrl.value = selectedServer;
  saveConfig();
  syncServerPresetSelectFromCurrentConfig(loadServerPresets());
});
elements.modelPresetSelect?.addEventListener("change", () => {
  const selectedModel = sanitizeModelName(elements.modelPresetSelect.value);
  elements.modelNameInput.value = selectedModel;
  saveConfig();
  syncModelPresetSelectFromCurrentConfig(loadModelPresets());
});
elements.editServerButton?.addEventListener("click", editServerPresets);
elements.editModelsButton?.addEventListener("click", editModelPresets);
window.addEventListener("beforeunload", handleWindowUnload);

async function initialize() {
  initRobotFace();
  try {
    const response = await fetch("/api/status", { cache: "no-store" });
    const status = await response.json();
    elements.serverUrl.value = status.server_url;
  } catch (error) {
    addLog(`本地控制器状态读取失败：${error.message}`, "error");
  }
  loadSavedConfig();
  syncServerPresetSelectFromCurrentConfig(loadServerPresets());
  syncModelPresetSelectFromCurrentConfig(loadModelPresets());
  resetTurnUi();
  await Promise.all([checkHealth({ log: true }), refreshPorts({ log: true })]);
}

initialize();
