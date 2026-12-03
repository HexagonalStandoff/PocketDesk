(() => {
  "use strict";

  const STORAGE_KEY = "pocketdesk_auth_v1";
  const PREFS_KEY = "pocketdesk_prefs_v1";

  const $ = (id) => document.getElementById(id);

  const pairView = $("pairView");
  const deskView = $("deskView");
  const connStatus = $("connStatus");
  const connStatusText = $("connStatusText");
  const pairForm = $("pairForm");
  const pinInput = $("pinInput");
  const deviceNameInput = $("deviceNameInput");
  const pairError = $("pairError");
  const pairBtn = $("pairBtn");

  const topBar = $("topBar");
  const hideBarBtn = $("hideBarBtn");
  const showBarPill = $("showBarPill");
  const liveDot = $("liveDot");
  const latencyBadge = $("latencyBadge");
  const viewOnlyBadge = $("viewOnlyBadge");

  const screenStage = $("screenStage");
  const canvas = $("screenCanvas");
  const ctx = canvas.getContext("2d", { alpha: false });
  const emptyOverlay = $("emptyOverlay");
  const tapRipple = $("tapRipple");

  const trackpadArea = $("trackpadArea");
  const trackpadSurface = $("trackpadSurface");
  const leftClickBtn = $("leftClickBtn");
  const rightClickBtn = $("rightClickBtn");

  const kbdToggleBtn = $("kbdToggleBtn");
  const kbdDrawer = $("kbdDrawer");
  const imeInput = $("imeInput");
  const closeKbdBtn = $("closeKbdBtn");

  const settingsBtn = $("settingsBtn");
  const settingsBackdrop = $("settingsBackdrop");
  const closeSettingsBtn = $("closeSettingsBtn");
  const monitorSelect = $("monitorSelect");
  const presetSwitch = $("presetSwitch");
  const sensSlider = $("sensSlider");
  const sensVal = $("sensVal");
  const wakeLockToggle = $("wakeLockToggle");
  const fullscreenBtn = $("fullscreenBtn");
  const endpointsList = $("endpointsList");
  const fingerprintText = $("fingerprintText");
  const unpairBtn = $("unpairBtn");

  // State
  let ws = null;
  let reconnectTimer = null;
  let pingTimer = null;
  let lastPingSent = 0;
  let pendingHashPin = null;
  let authed = false;
  let viewOnly = false;
  let mode = "pad"; // "touch" | "pad" | "view"
  let activeMods = new Set();

  let currentBitmap = null;
  let cursorNorm = { x: -1, y: -1 };
  let viewTransform = { zoom: 1, panX: 0, panY: 0 };
  let lastDrawRect = { x: 0, y: 0, w: 1, h: 1 };
  let wakeLock = null;

  const prefs = loadPrefs();
  sensSlider.value = String(prefs.sensitivity);
  sensVal.textContent = `${prefs.sensitivity.toFixed(1)}×`;
  wakeLockToggle.checked = prefs.wakeLock;
  setPresetActive(prefs.preset);

  function loadAuth() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  }

  function saveAuth(auth) {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(auth));
    } catch {}
  }

  function clearAuth() {
    try {
      localStorage.removeItem(STORAGE_KEY);
    } catch {}
  }

  function loadPrefs() {
    const defaults = { preset: "balanced", sensitivity: 1.4, wakeLock: true, mode: "pad" };
    try {
      const raw = localStorage.getItem(PREFS_KEY);
      return raw ? { ...defaults, ...JSON.parse(raw) } : defaults;
    } catch {
      return defaults;
    }
  }

  function savePrefs() {
    try {
      localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
    } catch {}
  }

  function guessDeviceName() {
    const ua = navigator.userAgent || "";
    if (/iPhone/i.test(ua)) return "iPhone";
    if (/iPad/i.test(ua)) return "iPad";
    if (/Android/i.test(ua)) return "Android Phone";
    return "Mobile Browser";
  }

  deviceNameInput.value = guessDeviceName();

  // Extract QR #pair=XXXXXX fragment without keeping it in browser history
  if (location.hash) {
    const match = location.hash.match(/pair=(\d{6})/);
    if (match) {
      pendingHashPin = match[1];
      pinInput.value = pendingHashPin;
      history.replaceState(null, "", location.pathname + location.search);
    }
  }

  function setStatus(text, state) {
    connStatusText.textContent = text;
    const dot = connStatus.querySelector(".dot");
    dot.classList.remove("online", "error");
    liveDot.classList.remove("online", "error");
    if (state === "online") {
      dot.classList.add("online");
      liveDot.classList.add("online");
    } else if (state === "error") {
      dot.classList.add("error");
      liveDot.classList.add("error");
    }
  }

  function showError(msg) {
    pairError.textContent = msg;
    pairError.classList.remove("hidden");
  }

  function hideError() {
    pairError.classList.add("hidden");
    pairError.textContent = "";
  }

  function sendJson(obj) {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(obj));
    }
  }

  // ---------------- WebSocket Connection ----------------
  function connect() {
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${location.host}/ws`;
    setStatus("Connecting…", "");

    ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";

    ws.onopen = () => {
      setStatus("Encrypted channel ready", "online");
      if (pingTimer) clearInterval(pingTimer);
      pingTimer = setInterval(() => {
        if (ws && ws.readyState === WebSocket.OPEN) {
          lastPingSent = performance.now();
          sendJson({ type: "ping", ts: Date.now() });
        }
      }, 3000);

      const saved = loadAuth();
      if (saved && saved.device_id && saved.device_token && !pendingHashPin) {
        sendJson({
          type: "auth",
          device_id: saved.device_id,
          device_token: saved.device_token,
        });
      } else if (pendingHashPin) {
        const pin = pendingHashPin;
        pendingHashPin = null;
        sendJson({
          type: "pair",
          pin,
          device_name: deviceNameInput.value.trim() || guessDeviceName(),
        });
      }
    };

    ws.onmessage = (ev) => {
      if (typeof ev.data === "string") {
        handleJsonMessage(JSON.parse(ev.data));
      } else if (ev.data instanceof ArrayBuffer) {
        handleBinaryFrame(ev.data);
      }
    };

    ws.onclose = (ev) => {
      if (pingTimer) {
        clearInterval(pingTimer);
        pingTimer = null;
      }
      authed = false;
      if (ev.code === 4001 || ev.code === 4003) {
        clearAuth();
        showPairView();
        showError(ev.reason || "Device unpaired or revoked by host.");
        setStatus("Disconnected", "error");
        return;
      }
      setStatus("Reconnecting…", "");
      reconnectTimer = setTimeout(connect, 1800);
    };

    ws.onerror = () => {
      setStatus("Connection error", "error");
    };
  }

  function handleJsonMessage(msg) {
    switch (msg.type) {
      case "auth_required":
        pairBtn.disabled = false;
        break;
      case "paired":
        saveAuth({
          device_id: msg.device_id,
          device_token: msg.device_token,
          device_name: msg.device_name,
          endpoints: msg.endpoints || [],
        });
        enterWorkspace(msg);
        break;
      case "authed": {
        const cur = loadAuth();
        if (cur && Array.isArray(msg.endpoints)) {
          saveAuth({ ...cur, endpoints: msg.endpoints });
        }
        enterWorkspace(msg);
        break;
      }
      case "pair_error":
        pairBtn.disabled = false;
        showError(msg.error || "Invalid pairing code.");
        break;
      case "auth_error":
        clearAuth();
        showPairView();
        showError(msg.error || "Session expired. Pair again.");
        break;
      case "state":
        updateWorkspaceState(msg);
        break;
      case "cursor":
        cursorNorm.x = msg.cx;
        cursorNorm.y = msg.cy;
        renderCanvas();
        break;
      case "pong":
        if (lastPingSent > 0) {
          const rtt = Math.round(performance.now() - lastPingSent);
          latencyBadge.textContent = `${rtt} ms`;
        }
        break;
    }
  }

  function showPairView() {
    deskView.classList.add("hidden");
    pairView.classList.remove("hidden");
    releaseWakeLock();
  }

  function enterWorkspace(msg) {
    authed = true;
    hideError();
    pairView.classList.add("hidden");
    deskView.classList.remove("hidden");
    if (msg.fingerprint) {
      fingerprintText.textContent = msg.fingerprint;
    }
    updateWorkspaceState(msg);
    setMode(prefs.mode || "pad");
    sendJson({
      type: "stream_config",
      monitor_id: msg.monitor_id || 1,
      preset: prefs.preset,
    });
    if (prefs.wakeLock) requestWakeLock();
    resizeCanvas();
  }

  function updateWorkspaceState(msg) {
    viewOnly = Boolean(msg.view_only);
    viewOnlyBadge.classList.toggle("hidden", !viewOnly);
    if (Array.isArray(msg.endpoints) && endpointsList) {
      endpointsList.innerHTML = "";
      for (const ep of msg.endpoints) {
        const a = document.createElement("a");
        a.className = "endpoint-link";
        a.href = ep.url;
        a.textContent = `${ep.label}: ${ep.url}`;
        endpointsList.appendChild(a);
      }
    }
    if (Array.isArray(msg.monitors)) {
      const current = msg.monitor_id || Number(monitorSelect.value) || 1;
      monitorSelect.innerHTML = "";
      for (const m of msg.monitors) {
        const opt = document.createElement("option");
        opt.value = String(m.id);
        opt.textContent = m.name;
        if (m.id === current) opt.selected = true;
        monitorSelect.appendChild(opt);
      }
    }
  }

  // ---------------- Pairing Form ----------------
  pairForm.addEventListener("submit", (e) => {
    e.preventDefault();
    hideError();
    const pin = pinInput.value.replace(/\D/g, "");
    if (pin.length !== 6) {
      showError("Please enter the 6-digit code.");
      return;
    }
    pairBtn.disabled = true;
    sendJson({
      type: "pair",
      pin,
      device_name: deviceNameInput.value.trim() || guessDeviceName(),
    });
  });

  pinInput.addEventListener("input", () => {
    pinInput.value = pinInput.value.replace(/\D/g, "").slice(0, 6);
  });

  // ---------------- Binary Frame Decoder & Renderer ----------------
  async function handleBinaryFrame(buffer) {
    if (buffer.byteLength < 20) return;
    const view = new DataView(buffer);
    if (view.getUint8(0) !== 0x50 || view.getUint8(1) !== 1) return;

    const seq = view.getUint32(4);
    cursorNorm.x = view.getFloat32(8);
    cursorNorm.y = view.getFloat32(12);

    const jpegBytes = buffer.slice(20);
    const blob = new Blob([jpegBytes], { type: "image/jpeg" });

    try {
      const bmp = await createImageBitmap(blob);
      if (currentBitmap) currentBitmap.close();
      currentBitmap = bmp;
      emptyOverlay.classList.add("hidden");
      renderCanvas();
      sendJson({ type: "frame_ack", seq });
    } catch {
      sendJson({ type: "frame_ack", seq });
    }
  }

  function resizeCanvas() {
    const rect = screenStage.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2.5);
    canvas.width = Math.max(1, Math.round(rect.width * dpr));
    canvas.height = Math.max(1, Math.round(rect.height * dpr));
    renderCanvas();
  }

  function clampPan() {
    if (viewTransform.zoom <= 1.01) {
      viewTransform.zoom = 1;
      viewTransform.panX = 0;
      viewTransform.panY = 0;
      return;
    }
    const maxPanX = (canvas.width * (viewTransform.zoom - 1)) / 2;
    const maxPanY = (canvas.height * (viewTransform.zoom - 1)) / 2;
    viewTransform.panX = Math.max(-maxPanX, Math.min(maxPanX, viewTransform.panX));
    viewTransform.panY = Math.max(-maxPanY, Math.min(maxPanY, viewTransform.panY));
  }

  function renderCanvas() {
    const cw = canvas.width;
    const ch = canvas.height;
    ctx.fillStyle = "#050709";
    ctx.fillRect(0, 0, cw, ch);

    if (!currentBitmap) return;

    const iw = currentBitmap.width;
    const ih = currentBitmap.height;
    const scale = Math.min(cw / iw, ch / ih);
    const baseW = iw * scale;
    const baseH = ih * scale;

    clampPan();
    const drawW = baseW * viewTransform.zoom;
    const drawH = baseH * viewTransform.zoom;
    const drawX = (cw - drawW) / 2 + viewTransform.panX;
    const drawY = (ch - drawH) / 2 + viewTransform.panY;

    lastDrawRect = { x: drawX, y: drawY, w: drawW, h: drawH };
    ctx.drawImage(currentBitmap, drawX, drawY, drawW, drawH);

    // Subtle crisp remote cursor indicator
    if (cursorNorm.x >= 0 && cursorNorm.x <= 1 && cursorNorm.y >= 0 && cursorNorm.y <= 1) {
      const cx = drawX + cursorNorm.x * drawW;
      const cy = drawY + cursorNorm.y * drawH;
      const r = Math.max(4, Math.min(8, cw * 0.007));

      ctx.save();
      ctx.beginPath();
      ctx.arc(cx, cy, r, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(96, 165, 250, 0.28)";
      ctx.fill();
      ctx.lineWidth = 2;
      ctx.strokeStyle = "#ffffff";
      ctx.stroke();

      ctx.beginPath();
      ctx.arc(cx, cy, 2, 0, Math.PI * 2);
      ctx.fillStyle = "#0b0d10";
      ctx.fill();
      ctx.restore();
    }
  }

  function stageClientToNorm(clientX, clientY) {
    const rect = canvas.getBoundingClientRect();
    const dprX = canvas.width / Math.max(1, rect.width);
    const dprY = canvas.height / Math.max(1, rect.height);
    const px = (clientX - rect.left) * dprX;
    const py = (clientY - rect.top) * dprY;

    const nx = (px - lastDrawRect.x) / Math.max(1, lastDrawRect.w);
    const ny = (py - lastDrawRect.y) / Math.max(1, lastDrawRect.h);
    return {
      x: Math.max(0, Math.min(1, nx)),
      y: Math.max(0, Math.min(1, ny)),
    };
  }

  function showTapRipple(clientX, clientY) {
    const rect = screenStage.getBoundingClientRect();
    tapRipple.style.left = `${clientX - rect.left}px`;
    tapRipple.style.top = `${clientY - rect.top}px`;
    tapRipple.classList.remove("hidden");
    tapRipple.style.animation = "none";
    void tapRipple.offsetWidth;
    tapRipple.style.animation = "";
  }

  window.addEventListener("resize", resizeCanvas);
  new ResizeObserver(resizeCanvas).observe(screenStage);

  // ---------------- Mode Switching & Chrome ----------------
  function setMode(nextMode) {
    mode = nextMode;
    prefs.mode = nextMode;
    savePrefs();

    document.querySelectorAll(".mode-btn").forEach((btn) => {
      const active = btn.dataset.mode === nextMode;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", String(active));
    });

    trackpadArea.classList.toggle("hidden", nextMode !== "pad");
    if (nextMode === "pad") {
      viewTransform = { zoom: 1, panX: 0, panY: 0 };
    }
    requestAnimationFrame(resizeCanvas);
  }

  document.querySelectorAll(".mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => setMode(btn.dataset.mode));
  });

  hideBarBtn.addEventListener("click", () => {
    topBar.classList.add("hidden");
    showBarPill.classList.remove("hidden");
    requestAnimationFrame(resizeCanvas);
  });

  showBarPill.addEventListener("click", () => {
    showBarPill.classList.add("hidden");
    topBar.classList.remove("hidden");
    requestAnimationFrame(resizeCanvas);
  });

  // ---------------- Monitor Stage Touch / Pinch / Direct Input ----------------
  let stageGesture = null;
  let lastStageTapTime = 0;
  let lastStageTapPos = { x: 0, y: 0 };

  function touchDist(t1, t2) {
    return Math.hypot(t2.clientX - t1.clientX, t2.clientY - t1.clientY);
  }

  function touchMid(t1, t2) {
    return { x: (t1.clientX + t2.clientX) / 2, y: (t1.clientY + t2.clientY) / 2 };
  }

  screenStage.addEventListener(
    "touchstart",
    (e) => {
      if (!authed) return;
      e.preventDefault();

      if (e.touches.length === 2) {
        if (stageGesture && stageGesture.longPressTimer) {
          clearTimeout(stageGesture.longPressTimer);
        }
        const t1 = e.touches[0];
        const t2 = e.touches[1];
        stageGesture = {
          kind: "two",
          startDist: touchDist(t1, t2),
          lastDist: touchDist(t1, t2),
          lastMid: touchMid(t1, t2),
          startZoom: viewTransform.zoom,
          pinched: false,
        };
        return;
      }

      if (e.touches.length === 1 && mode === "touch") {
        const t = e.touches[0];
        const g = {
          kind: "one",
          startX: t.clientX,
          startY: t.clientY,
          lastX: t.clientX,
          lastY: t.clientY,
          moved: false,
          dragging: false,
          longPressed: false,
          longPressTimer: null,
        };
        g.longPressTimer = setTimeout(() => {
          if (!g.moved && stageGesture === g) {
            g.longPressed = true;
            const norm = stageClientToNorm(g.startX, g.startY);
            sendJson({ type: "mouse_abs", x: norm.x, y: norm.y, action: "rclick" });
            showTapRipple(g.startX, g.startY);
          }
        }, 460);
        stageGesture = g;
      } else if (e.touches.length === 1 && viewTransform.zoom > 1.02) {
        const t = e.touches[0];
        stageGesture = {
          kind: "pan",
          lastX: t.clientX,
          lastY: t.clientY,
        };
      }
    },
    { passive: false }
  );

  screenStage.addEventListener(
    "touchmove",
    (e) => {
      if (!authed || !stageGesture) return;
      e.preventDefault();

      if (e.touches.length === 2 && stageGesture.kind === "two") {
        const t1 = e.touches[0];
        const t2 = e.touches[1];
        const dist = touchDist(t1, t2);
        const mid = touchMid(t1, t2);
        const dpr = Math.min(window.devicePixelRatio || 1, 2.5);

        if (Math.abs(dist - stageGesture.startDist) > 16) {
          stageGesture.pinched = true;
        }

        if (stageGesture.pinched || viewTransform.zoom > 1.05) {
          const factor = dist / Math.max(10, stageGesture.lastDist);
          viewTransform.zoom = Math.max(1, Math.min(4, viewTransform.zoom * factor));
          viewTransform.panX += (mid.x - stageGesture.lastMid.x) * dpr;
          viewTransform.panY += (mid.y - stageGesture.lastMid.y) * dpr;
          renderCanvas();
        } else if (mode === "touch") {
          const dy = (mid.y - stageGesture.lastMid.y) * 0.05;
          const dx = (mid.x - stageGesture.lastMid.x) * 0.05;
          if (Math.abs(dy) > 0.05 || Math.abs(dx) > 0.05) {
            sendJson({ type: "scroll", dx: -dx, dy: -dy });
          }
        }
        stageGesture.lastDist = dist;
        stageGesture.lastMid = mid;
        return;
      }

      if (e.touches.length === 1 && stageGesture.kind === "one") {
        const t = e.touches[0];
        const dist = Math.hypot(t.clientX - stageGesture.startX, t.clientY - stageGesture.startY);
        if (dist > 8 && !stageGesture.moved) {
          stageGesture.moved = true;
          if (stageGesture.longPressTimer) clearTimeout(stageGesture.longPressTimer);
          if (!stageGesture.longPressed) {
            stageGesture.dragging = true;
            const norm = stageClientToNorm(stageGesture.startX, stageGesture.startY);
            sendJson({ type: "mouse_abs", x: norm.x, y: norm.y, action: "down", button: "left" });
          }
        }
        if (stageGesture.dragging) {
          const norm = stageClientToNorm(t.clientX, t.clientY);
          sendJson({ type: "mouse_abs", x: norm.x, y: norm.y, action: "move" });
        }
        stageGesture.lastX = t.clientX;
        stageGesture.lastY = t.clientY;
      } else if (e.touches.length === 1 && stageGesture.kind === "pan") {
        const t = e.touches[0];
        const dpr = Math.min(window.devicePixelRatio || 1, 2.5);
        viewTransform.panX += (t.clientX - stageGesture.lastX) * dpr;
        viewTransform.panY += (t.clientY - stageGesture.lastY) * dpr;
        stageGesture.lastX = t.clientX;
        stageGesture.lastY = t.clientY;
        renderCanvas();
      }
    },
    { passive: false }
  );

  screenStage.addEventListener(
    "touchend",
    (e) => {
      if (!stageGesture) return;
      if (stageGesture.longPressTimer) clearTimeout(stageGesture.longPressTimer);

      if (stageGesture.kind === "one") {
        if (stageGesture.dragging) {
          const norm = stageClientToNorm(stageGesture.lastX, stageGesture.lastY);
          sendJson({ type: "mouse_abs", x: norm.x, y: norm.y, action: "up", button: "left" });
        } else if (!stageGesture.moved && !stageGesture.longPressed) {
          const now = performance.now();
          const nearPrev =
            Math.hypot(stageGesture.startX - lastStageTapPos.x, stageGesture.startY - lastStageTapPos.y) < 22;
          const isDbl = now - lastStageTapTime < 260 && nearPrev;
          const norm = stageClientToNorm(stageGesture.startX, stageGesture.startY);
          sendJson({
            type: "mouse_abs",
            x: norm.x,
            y: norm.y,
            action: isDbl ? "dblclick" : "click",
            button: "left",
          });
          showTapRipple(stageGesture.startX, stageGesture.startY);
          lastStageTapTime = isDbl ? 0 : now;
          lastStageTapPos = { x: stageGesture.startX, y: stageGesture.startY };
        }
      }
      if (e.touches.length === 0) stageGesture = null;
    },
    { passive: false }
  );

  // Desktop mouse fallback when testing Touch mode in desktop browser
  screenStage.addEventListener("click", (e) => {
    if (mode !== "touch" || !authed) return;
    if ("ontouchstart" in window) return;
    const norm = stageClientToNorm(e.clientX, e.clientY);
    sendJson({ type: "mouse_abs", x: norm.x, y: norm.y, action: "click", button: "left" });
    showTapRipple(e.clientX, e.clientY);
  });

  // ---------------- Ergonomic Trackpad ----------------
  let padState = null;
  let lastPadTapEnd = 0;

  trackpadSurface.addEventListener(
    "touchstart",
    (e) => {
      if (!authed) return;
      e.preventDefault();

      if (e.touches.length === 2) {
        const mid = touchMid(e.touches[0], e.touches[1]);
        padState = {
          fingers: 2,
          startTime: performance.now(),
          lastMid: mid,
          totalMove: 0,
          dragging: false,
        };
        return;
      }

      if (e.touches.length === 1) {
        const t = e.touches[0];
        const now = performance.now();
        const isTapDrag = now - lastPadTapEnd < 240;
        padState = {
          fingers: 1,
          startTime: now,
          startX: t.clientX,
          startY: t.clientY,
          lastX: t.clientX,
          lastY: t.clientY,
          totalMove: 0,
          dragging: isTapDrag,
        };
        if (isTapDrag) {
          sendJson({ type: "mouse_btn", button: "left", action: "down" });
        }
      }
    },
    { passive: false }
  );

  trackpadSurface.addEventListener(
    "touchmove",
    (e) => {
      if (!authed || !padState) return;
      e.preventDefault();

      if (e.touches.length === 2 && padState.fingers === 2) {
        const mid = touchMid(e.touches[0], e.touches[1]);
        const dx = mid.x - padState.lastMid.x;
        const dy = mid.y - padState.lastMid.y;
        padState.totalMove += Math.hypot(dx, dy);
        padState.lastMid = mid;
        sendJson({ type: "scroll", dx: -dx * 0.045, dy: -dy * 0.045 });
        return;
      }

      if (e.touches.length === 1 && padState.fingers === 1) {
        const t = e.touches[0];
        const rawDx = t.clientX - padState.lastX;
        const rawDy = t.clientY - padState.lastY;
        const step = Math.hypot(rawDx, rawDy);
        padState.totalMove += step;
        padState.lastX = t.clientX;
        padState.lastY = t.clientY;

        // Subtle acceleration curve for both precision & fast travel
        const accel = 1 + Math.min(1.6, step * 0.045);
        const mult = prefs.sensitivity * accel;
        sendJson({ type: "mouse_rel", dx: rawDx * mult, dy: rawDy * mult });
      }
    },
    { passive: false }
  );

  trackpadSurface.addEventListener(
    "touchend",
    (e) => {
      if (!padState) return;
      const elapsed = performance.now() - padState.startTime;

      if (padState.fingers === 1) {
        if (padState.dragging) {
          sendJson({ type: "mouse_btn", button: "left", action: "up" });
        } else if (elapsed < 220 && padState.totalMove < 9) {
          sendJson({ type: "mouse_btn", button: "left", action: "click" });
          lastPadTapEnd = performance.now();
        }
      } else if (padState.fingers === 2) {
        if (elapsed < 240 && padState.totalMove < 12) {
          sendJson({ type: "mouse_btn", button: "right", action: "click" });
        }
      }

      if (e.touches.length === 0) padState = null;
    },
    { passive: false }
  );

  leftClickBtn.addEventListener("click", () => {
    sendJson({ type: "mouse_btn", button: "left", action: "click" });
  });
  rightClickBtn.addEventListener("click", () => {
    sendJson({ type: "mouse_btn", button: "right", action: "click" });
  });

  // ---------------- Virtual Keyboard & Mobile IME ----------------
  const SENTINEL = " ";
  let isComposing = false;

  function resetImeSentinel() {
    imeInput.value = SENTINEL;
    try {
      imeInput.setSelectionRange(1, 1);
    } catch {}
  }

  function clearMods() {
    if (activeMods.size === 0) return;
    activeMods.clear();
    document.querySelectorAll(".key-pill.mod").forEach((b) => b.classList.remove("active"));
  }

  function toggleKeyboard(open) {
    const show = open !== undefined ? open : kbdDrawer.classList.contains("hidden");
    kbdDrawer.classList.toggle("hidden", !show);
    kbdToggleBtn.classList.toggle("active", show);
    if (show) {
      resetImeSentinel();
      imeInput.focus();
    } else {
      imeInput.blur();
      clearMods();
    }
    requestAnimationFrame(resizeCanvas);
  }

  kbdToggleBtn.addEventListener("click", () => toggleKeyboard());
  closeKbdBtn.addEventListener("click", () => toggleKeyboard(false));

  document.querySelectorAll(".key-pill.mod").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      const mod = btn.dataset.mod;
      if (activeMods.has(mod)) {
        if (mod === "win" && activeMods.size === 1) {
          sendJson({ type: "key", key: "win", modifiers: [], action: "tap" });
        }
        activeMods.delete(mod);
        btn.classList.remove("active");
      } else {
        activeMods.add(mod);
        btn.classList.add("active");
      }
      imeInput.focus();
    });
  });

  document.querySelectorAll(".key-pill[data-key]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      sendJson({
        type: "key",
        key: btn.dataset.key,
        modifiers: Array.from(activeMods),
        action: "tap",
      });
      clearMods();
      imeInput.focus();
    });
  });

  imeInput.addEventListener("compositionstart", () => {
    isComposing = true;
  });

  imeInput.addEventListener("compositionend", (e) => {
    isComposing = false;
    const val = imeInput.value.startsWith(SENTINEL)
      ? imeInput.value.slice(1)
      : imeInput.value;
    if (val) {
      sendJson({ type: "key_text", text: val, modifiers: Array.from(activeMods) });
      clearMods();
    }
    resetImeSentinel();
  });

  imeInput.addEventListener("input", () => {
    if (isComposing) return;
    const val = imeInput.value;
    if (val.length === 0) {
      // Backspace deleted the sentinel space
      sendJson({ type: "key", key: "Backspace", modifiers: Array.from(activeMods), action: "tap" });
      clearMods();
      resetImeSentinel();
      return;
    }
    const text = val.startsWith(SENTINEL) ? val.slice(1) : val;
    if (text) {
      sendJson({ type: "key_text", text, modifiers: Array.from(activeMods) });
      clearMods();
    }
    resetImeSentinel();
  });

  imeInput.addEventListener("keydown", (e) => {
    const special = ["Enter", "Escape", "Tab", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Delete"];
    if (special.includes(e.key)) {
      e.preventDefault();
      sendJson({
        type: "key",
        key: e.key,
        modifiers: Array.from(activeMods),
        action: "tap",
      });
      clearMods();
      resetImeSentinel();
    }
  });

  // ---------------- Settings & Wake Lock ----------------
  function setPresetActive(name) {
    presetSwitch.querySelectorAll("button").forEach((b) => {
      b.classList.toggle("active", b.dataset.preset === name);
    });
  }

  settingsBtn.addEventListener("click", () => settingsBackdrop.classList.remove("hidden"));
  closeSettingsBtn.addEventListener("click", () => settingsBackdrop.classList.add("hidden"));
  settingsBackdrop.addEventListener("click", (e) => {
    if (e.target === settingsBackdrop) settingsBackdrop.classList.add("hidden");
  });

  monitorSelect.addEventListener("change", () => {
    sendJson({ type: "stream_config", monitor_id: Number(monitorSelect.value) });
    viewTransform = { zoom: 1, panX: 0, panY: 0 };
  });

  presetSwitch.querySelectorAll("button").forEach((btn) => {
    btn.addEventListener("click", () => {
      prefs.preset = btn.dataset.preset;
      savePrefs();
      setPresetActive(prefs.preset);
      sendJson({ type: "stream_config", preset: prefs.preset });
    });
  });

  sensSlider.addEventListener("input", () => {
    prefs.sensitivity = Number(sensSlider.value);
    sensVal.textContent = `${prefs.sensitivity.toFixed(1)}×`;
    savePrefs();
  });

  wakeLockToggle.addEventListener("change", () => {
    prefs.wakeLock = wakeLockToggle.checked;
    savePrefs();
    if (prefs.wakeLock) requestWakeLock();
    else releaseWakeLock();
  });

  fullscreenBtn.addEventListener("click", () => {
    if (!document.fullscreenElement) {
      document.documentElement.requestFullscreen?.().catch(() => {});
    } else {
      document.exitFullscreen?.().catch(() => {});
    }
  });

  unpairBtn.addEventListener("click", () => {
    sendJson({ type: "unpair" });
    clearAuth();
    settingsBackdrop.classList.add("hidden");
    showPairView();
  });

  async function requestWakeLock() {
    try {
      if ("wakeLock" in navigator && !wakeLock) {
        wakeLock = await navigator.wakeLock.request("screen");
        wakeLock.addEventListener("release", () => {
          wakeLock = null;
        });
      }
    } catch {}
  }

  function releaseWakeLock() {
    if (wakeLock) {
      wakeLock.release().catch(() => {});
      wakeLock = null;
    }
  }

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && authed && prefs.wakeLock) {
      requestWakeLock();
      sendJson({ type: "request_keyframe" });
    }
  });

  connect();
})();
