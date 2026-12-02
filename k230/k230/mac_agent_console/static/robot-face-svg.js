/**
 * K230 表情 SVG 引擎 —— 与 K230 端 k230_companion_face.py 几何参数对齐
 *
 * 视口: 640 × 480（和 K230 屏幕一致，CSS 负责缩放）
 * 参数: eye_open [0..1], mouth_open [0..1], eye_offset [px]
 * 状态: idle / thinking / speaking / sleeping / error
 * 表情: neutral / happy / confused / sleepy / focused / curious
 * 动画: blink / wake_up / happy / confused / error
 *
 * 用法:
 *   const face = createRobotFace(containerEl);
 *   face.setState({ state: "thinking", expression: "focused" });
 *   face.setAnimation("blink");
 *   face.start();
 */

(function (global) {
  "use strict";

  // —— 颜色常量（与 K230 端一致） ——
  const COLOR = {
    bg: "#101827",
    surface: "#182235",
    panel: "#1e2a40",
    border: "#374660",
    text: "#eef4ff",
    muted: "#a8b5cc",
    blue: "#6f7cff",
    blueLight: "#9e75ff",
    green: "#55c988",
    white: "#ffffff",
    error: "#ff646e",
  };

  // —— 几何常量（与 K230 端 640×480 对齐） ——
  const W = 640;
  const H = 480;
  const CX = 320;
  const CY = 190; // SCREEN_CENTER_Y
  const HEAD_R_OUTER = 96;
  const HEAD_R_INNER = 82;
  const EYE_Y = CY - 18;
  const EYE_SPACING = 36;
  const EYE_RADIUS = 8;
  const MOUTH_Y_SPEAK = CY + 32;
  const MOUTH_Y_NORMAL = CY + 30;
  const MOUTH_LEFT = 288;
  const MOUTH_RIGHT = 350;
  const MOUTH_CX = 319;

  // 动画时长
  const BLINK_DURATION = 220;   // ms
  const WAKE_DURATION = 1700;   // ms
  const ERROR_DURATION = 1800;  // ms
  const HAPPY_DURATION = 1400;  // ms
  const CONFUSED_DURATION = 1500; // ms

  function createRobotFace(container, options) {
    options = options || {};

    // —— SVG 骨架 ——
    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.setAttribute("preserveAspectRatio", "xMidYMid meet");
    svg.style.width = "100%";
    svg.style.height = "100%";
    svg.style.display = "block";

    // 背景
    const bg = _el(svgNS, "rect", { x: 0, y: 0, width: W, height: H, fill: COLOR.bg });
    svg.appendChild(bg);

    // 顶部状态栏
    const topBar = _el(svgNS, "rect", { x: 0, y: 0, width: W, height: 56, fill: COLOR.surface });
    svg.appendChild(topBar);

    const brandText = _text(svgNS, 24, 35, "K230 AI", { fill: COLOR.text, "font-size": 28, "font-family": "system-ui, sans-serif", "font-weight": 600 });
    svg.appendChild(brandText);

    const statusText = _text(svgNS, 24, 50, "就绪", { fill: COLOR.muted, "font-size": 18, "font-family": "system-ui, sans-serif" });
    svg.appendChild(statusText);

    // 头部
    const headOuter = _el(svgNS, "circle", { cx: CX, cy: CY, r: HEAD_R_OUTER, fill: COLOR.blue });
    svg.appendChild(headOuter);
    const headInner = _el(svgNS, "circle", { cx: CX, cy: CY, r: HEAD_R_INNER, fill: COLOR.blueLight });
    svg.appendChild(headInner);

    // 眼睛（左 / 右）
    const leftEye = _eye(svgNS, CX - EYE_SPACING, EYE_Y, EYE_RADIUS);
    const rightEye = _eye(svgNS, CX + EYE_SPACING, EYE_Y, EYE_RADIUS);
    svg.appendChild(leftEye.group);
    svg.appendChild(rightEye.group);

    // 嘴巴
    const mouthGroup = _el(svgNS, "g", {});
    const mouthLine1 = _el(svgNS, "line", {
      x1: MOUTH_LEFT, y1: MOUTH_Y_NORMAL + 7,
      x2: MOUTH_RIGHT, y2: MOUTH_Y_NORMAL + 7,
      stroke: COLOR.white, "stroke-width": 4, "stroke-linecap": "round",
    });
    mouthGroup.appendChild(mouthLine1);
    svg.appendChild(mouthGroup);

    // zzz 文字（sleeping）
    const zzzText = _text(svgNS, 300, 276, "zzz", {
      fill: COLOR.muted, "font-size": 24, "font-family": "system-ui, sans-serif",
      opacity: 0,
    });
    svg.appendChild(zzzText);

    // 错误感叹号
    const errorMark = _text(svgNS, 560, 278, "!", {
      fill: COLOR.error, "font-size": 24, "font-weight": 700,
      "font-family": "system-ui, sans-serif", opacity: 0,
    });
    svg.appendChild(errorMark);

    // thinking 三个点
    const thinkGroup = _el(svgNS, "g", { opacity: 0 });
    const thinkDots = [];
    for (let i = 0; i < 3; i++) {
      const dot = _el(svgNS, "circle", {
        cx: 286 + i * 24, cy: 278, r: 5, fill: COLOR.white, opacity: 0.3,
      });
      thinkDots.push(dot);
      thinkGroup.appendChild(dot);
    }
    svg.appendChild(thinkGroup);

    // —— 内部状态 ——
    const state = {
      systemState: "idle",     // idle / thinking / speaking / sleeping / error
      expression: "neutral",   // neutral / happy / confused / sleepy / focused / curious
      activeAnimation: null,   // { name, startedAt, duration }
      blinkNextAt: 0,          // 下次自动眨眼时间戳
      saccadeUntil: 0,
      saccadeStart: 0,
      saccadeFrom: 0,
      saccadeTo: 0,
      sleepFactor: 0,          // 0 = 完全清醒，1 = 完全睡着
      wakeFactor: 1,           // 0 = 刚醒，1 = 完全醒
      rafId: null,
      running: false,
    };

    // —— 辅助函数 ——
    function _el(ns, tag, attrs) {
      const el = document.createElementNS(ns, tag);
      for (const k in attrs) el.setAttribute(k, attrs[k]);
      return el;
    }

    function _text(ns, x, y, str, attrs) {
      const t = _el(ns, "text", Object.assign({ x, y }, attrs));
      t.textContent = str;
      return t;
    }

    function _eye(ns, cx, cy, r) {
      const group = _el(ns, "g", { transform: `translate(0, 0)` });
      // 正常眼睛：白色椭圆（open 控制垂直缩放）
      const iris = _el(ns, "ellipse", {
        cx: 0, cy: 0, rx: r, ry: r, fill: COLOR.white,
      });
      group.appendChild(iris);
      // error 样式：X
      const xLine1 = _el(ns, "line", {
        x1: -r, y1: 2, x2: r, y2: -2, stroke: COLOR.white, "stroke-width": 4, "stroke-linecap": "round", opacity: 0,
      });
      const xLine2 = _el(ns, "line", {
        x1: -r, y1: -2, x2: r, y2: 2, stroke: COLOR.white, "stroke-width": 4, "stroke-linecap": "round", opacity: 0,
      });
      group.appendChild(xLine1);
      group.appendChild(xLine2);
      // 闭眼线
      const closedLine = _el(ns, "line", {
        x1: -r, y1: 0, x2: r, y2: 0, stroke: COLOR.white, "stroke-width": 5, "stroke-linecap": "round", opacity: 0,
      });
      group.appendChild(closedLine);
      group._cx = cx;
      group._cy = cy;
      group._iris = iris;
      group._x1 = xLine1;
      group._x2 = xLine2;
      group._closed = closedLine;
      return { group, iris: iris, x1: xLine1, x2: xLine2, closed: closedLine };
    }

    // —— 参数计算（与 K230 端 _compute_params 对齐） ——
    function _computeParams(now) {
      const isError = state.systemState === "error";
      const isSleeping = state.systemState === "sleeping";
      const isThinking = state.systemState === "thinking";
      const isSpeaking = state.systemState === "speaking";

      // eye_base_open
      let eyeBaseOpen;
      if (isSleeping) {
        eyeBaseOpen = state.sleepFactor > 0.75 ? 0.0 : 0.28;
      } else if (state.expression === "sleepy") {
        eyeBaseOpen = 0.46;
      } else if (state.expression === "focused") {
        eyeBaseOpen = 0.92;
      } else if (state.expression === "happy") {
        eyeBaseOpen = 0.98;
      } else if (state.expression === "confused") {
        eyeBaseOpen = 0.84;
      } else {
        eyeBaseOpen = 1.0;
      }
      if (isError) eyeBaseOpen = 0.9;

      if (state.sleepFactor > 0) {
        eyeBaseOpen *= Math.max(0.05, 1.0 - state.sleepFactor);
      }
      if (state.activeAnimation && state.activeAnimation.name === "wake_up") {
        eyeBaseOpen = Math.max(eyeBaseOpen, state.wakeFactor);
      }

      // blink_ratio
      let blinkRatio = 1.0;
      if (state.activeAnimation && state.activeAnimation.name === "blink") {
        const elapsed = now - state.activeAnimation.startedAt;
        const dur = state.activeAnimation.duration;
        if (dur > 0) {
          const p = Math.min(1, Math.max(0, elapsed / dur));
          if (p < 0.5) blinkRatio = 1.0 - (p / 0.5);
          else blinkRatio = (p - 0.5) / 0.5;
        }
      } else if (isSleeping) {
        blinkRatio = state.sleepFactor > 0.65 ? 0.0 : 0.2;
      }
      if (state.activeAnimation && state.activeAnimation.name === "confused") {
        blinkRatio *= 0.94;
      }

      // mouth_open
      let mouthOpen = 0.0;
      if (isSpeaking) {
        const phase = Math.floor(now / 170) % 4;
        mouthOpen = 0.18 + (phase % 2) * 0.18;
        if (state.activeAnimation && state.activeAnimation.name === "happy") {
          mouthOpen = Math.min(1.0, mouthOpen + 0.08);
        }
      } else if (isThinking) {
        mouthOpen = 0.10;
      } else if (state.expression === "happy") {
        mouthOpen = 0.22;
      } else if (state.expression === "focused") {
        mouthOpen = 0.06;
      } else if (isSleeping) {
        mouthOpen = 0.0;
      }

      // eye_offset（saccade）
      let eyeOffset = 0;
      if (state.saccadeUntil > now) {
        const total = state.saccadeUntil - state.saccadeStart;
        if (total <= 0) {
          eyeOffset = state.saccadeTo;
        } else {
          const p = Math.min(1, Math.max(0, (now - state.saccadeStart) / total));
          if (p < 0.45) {
            eyeOffset = state.saccadeFrom + (state.saccadeTo - state.saccadeFrom) * (p / 0.45);
          } else if (p > 0.8) {
            eyeOffset = state.saccadeTo * (1.0 - (p - 0.8) / 0.2);
          } else {
            eyeOffset = state.saccadeTo;
          }
        }
      }
      if (state.activeAnimation && state.activeAnimation.name === "confused") {
        eyeOffset += 6;
      }
      if (state.systemState === "idle" && state.expression === "curious") {
        eyeOffset = Math.max(-6, Math.min(6, eyeOffset + 2));
      }
      if (state.expression === "sleepy") {
        eyeOffset *= 0.5;
      }

      return {
        isError, isSleeping, isThinking, isSpeaking,
        eyeOpen: Math.max(0, Math.min(1, eyeBaseOpen * blinkRatio)),
        mouthOpen: Math.max(0, Math.min(1, mouthOpen)),
        eyeOffset,
      };
    }

    // —— 渲染 ——
    function _render(params) {
      const { isError, isSleeping, isThinking, isSpeaking, eyeOpen, mouthOpen, eyeOffset } = params;

      // 眼睛位置（eye_offset 平移）
      const leftX = CX - EYE_SPACING + eyeOffset;
      const rightX = CX + EYE_SPACING + eyeOffset;

      // 左眼
      _renderEye(leftEye, leftX, EYE_Y, eyeOpen, isError);
      // 右眼
      _renderEye(rightEye, rightX, EYE_Y, eyeOpen, isError);

      // 嘴巴
      _renderMouth(mouthOpen, isSpeaking);

      // zzz
      zzzText.setAttribute("opacity", isSleeping ? 1 : 0);

      // 错误感叹号
      errorMark.setAttribute("opacity", isError ? 1 : 0);

      // thinking 三点
      thinkGroup.setAttribute("opacity", isThinking ? 1 : 0);
      if (isThinking) {
        const idx = Math.floor(performance.now() / 260) % 3;
        thinkDots.forEach((dot, i) => {
          dot.setAttribute("opacity", i === idx ? 1 : 0.3);
        });
      }

      // 状态栏文字
      statusText.textContent = _statusLabel();
    }

    function _renderEye(eye, x, y, openRatio, isError) {
      eye.group.setAttribute("transform", `translate(${x}, ${y})`);

      if (isError) {
        // X 眼
        eye.iris.setAttribute("opacity", 0);
        eye.closed.setAttribute("opacity", 0);
        eye.x1.setAttribute("opacity", 1);
        eye.x2.setAttribute("opacity", 1);
        return;
      }

      eye.x1.setAttribute("opacity", 0);
      eye.x2.setAttribute("opacity", 0);

      if (openRatio <= 0.13) {
        // 一条线（闭眼）
        eye.iris.setAttribute("opacity", 0);
        eye.closed.setAttribute("opacity", 1);
        return;
      }

      // 正常睁眼：椭圆，ry 随 openRatio 缩放
      eye.closed.setAttribute("opacity", 0);
      eye.iris.setAttribute("opacity", 1);
      const ry = Math.max(2, EYE_RADIUS * (0.45 + 0.55 * openRatio));
      eye.iris.setAttribute("ry", ry);
    }

    function _renderMouth(openRatio, speaking) {
      // 清空嘴巴组
      while (mouthGroup.firstChild) mouthGroup.removeChild(mouthGroup.firstChild);

      const y = speaking ? MOUTH_Y_SPEAK : MOUTH_Y_NORMAL;

      if (speaking) {
        const amp = 9 * openRatio;
        const l1 = _el(svgNS, "line", {
          x1: MOUTH_LEFT, y1: y + amp, x2: MOUTH_CX, y2: y + amp + 2,
          stroke: COLOR.white, "stroke-width": 4, "stroke-linecap": "round",
        });
        const l2 = _el(svgNS, "line", {
          x1: MOUTH_CX, y1: y + amp + 2, x2: MOUTH_RIGHT, y2: y + amp,
          stroke: COLOR.white, "stroke-width": 4, "stroke-linecap": "round",
        });
        mouthGroup.appendChild(l1);
        mouthGroup.appendChild(l2);
        return;
      }

      if (openRatio > 0.16) {
        const l1 = _el(svgNS, "line", {
          x1: MOUTH_LEFT, y1: y, x2: MOUTH_CX - 3, y2: y,
          stroke: COLOR.white, "stroke-width": 4, "stroke-linecap": "round",
        });
        const l2 = _el(svgNS, "line", {
          x1: MOUTH_CX - 3, y1: y, x2: MOUTH_RIGHT, y2: y + 11,
          stroke: COLOR.white, "stroke-width": 4, "stroke-linecap": "round",
        });
        mouthGroup.appendChild(l1);
        mouthGroup.appendChild(l2);
      } else {
        const l = _el(svgNS, "line", {
          x1: MOUTH_LEFT, y1: y + 7, x2: MOUTH_RIGHT, y2: y + 7,
          stroke: COLOR.white, "stroke-width": 4, "stroke-linecap": "round",
        });
        mouthGroup.appendChild(l);
      }
    }

    function _statusLabel() {
      const map = {
        idle: "就绪",
        thinking: "思考中…",
        speaking: "说话中",
        sleeping: "休眠中",
        error: "错误",
      };
      return map[state.systemState] || state.systemState;
    }

    // —— 动画循环 ——
    function _tick() {
      if (!state.running) return;
      const now = performance.now();
      _updateAnimations(now);
      _maybeAutoBlink(now);
      _maybeSaccade(now);
      const params = _computeParams(now);
      _render(params);
      state.rafId = requestAnimationFrame(_tick);
    }

    function _updateAnimations(now) {
      if (!state.activeAnimation) return;
      const { name, startedAt, duration } = state.activeAnimation;
      const elapsed = now - startedAt;

      if (name === "wake_up") {
        state.wakeFactor = Math.min(1, elapsed / duration);
      }

      if (elapsed >= duration) {
        // 动画结束
        if (name === "error" || name === "happy" || name === "confused") {
          state.activeAnimation = null;
        } else if (name === "wake_up") {
          state.wakeFactor = 1.0;
          state.activeAnimation = null;
        } else if (name === "blink") {
          state.activeAnimation = null;
        }
      }
    }

    function _maybeAutoBlink(now) {
      if (state.activeAnimation) return;
      if (state.systemState === "sleeping") return;
      if (now < state.blinkNextAt) return;

      // 触发一次眨眼
      state.activeAnimation = {
        name: "blink",
        startedAt: now,
        duration: BLINK_DURATION,
      };
      // 下次眨眼：3~6 秒后
      state.blinkNextAt = now + 3000 + Math.random() * 3000;
    }

    function _maybeSaccade(now) {
      if (state.saccadeUntil > now) return;
      if (state.systemState === "sleeping") return;
      // 空闲时偶尔扫视
      if (Math.random() < 0.02) {
        const fromOff = 0;
        const toOff = Math.round((Math.random() - 0.5) * 12);
        state.saccadeFrom = fromOff;
        state.saccadeTo = toOff;
        state.saccadeStart = now;
        state.saccadeUntil = now + 400 + Math.random() * 200;
      }
    }

    // —— 公共 API ——
    function setState(opts) {
      if (opts.state !== undefined) state.systemState = opts.state;
      if (opts.expression !== undefined) state.expression = opts.expression;
    }

    function setAnimation(name, duration) {
      if (!name) {
        state.activeAnimation = null;
        return;
      }
      const durMap = {
        blink: BLINK_DURATION,
        wake_up: WAKE_DURATION,
        error: ERROR_DURATION,
        happy: HAPPY_DURATION,
        confused: CONFUSED_DURATION,
      };
      state.activeAnimation = {
        name,
        startedAt: performance.now(),
        duration: duration || durMap[name] || 1000,
      };
      if (name === "wake_up") {
        state.wakeFactor = 0;
      }
    }

    function sleep() {
      state.systemState = "sleeping";
      state.sleepFactor = 1.0;
    }

    function wake() {
      state.systemState = "idle";
      state.sleepFactor = 0;
      setAnimation("wake_up");
    }

    function start() {
      if (state.running) return;
      state.running = true;
      state.blinkNextAt = performance.now() + 2000;
      state.rafId = requestAnimationFrame(_tick);
    }

    function stop() {
      state.running = false;
      if (state.rafId) {
        cancelAnimationFrame(state.rafId);
        state.rafId = null;
      }
    }

    // —— 挂载 ——
    container.innerHTML = "";
    container.appendChild(svg);

    return {
      el: svg,
      setState,
      setAnimation,
      sleep,
      wake,
      start,
      stop,
      _state: state, // 调试用
    };
  }

  // 导出
  global.createRobotFace = createRobotFace;
})(typeof window !== "undefined" ? window : this);

