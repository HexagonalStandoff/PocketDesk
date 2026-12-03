(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const qrBox = $("qrBox");
  const pinDisplay = $("pinDisplay");
  const pinTimer = $("pinTimer");
  const pinProgress = $("pinProgress");
  const lockWarning = $("lockWarning");
  const phoneUrlText = $("phoneUrlText");
  const copyUrlBtn = $("copyUrlBtn");
  const rotatePinBtn = $("rotatePinBtn");
  const revokeAllBtn = $("revokeAllBtn");
  const viewOnlyToggle = $("viewOnlyToggle");
  const autostartToggle = $("autostartToggle");
  const deviceList = $("deviceList");
  const monitorTags = $("monitorTags");
  const fingerprintVal = $("fingerprintVal");
  const scopeTabs = $("scopeTabs");
  const tsStatusText = $("tsStatusText");
  const tsBadge = $("tsBadge");
  const tunnelStatusText = $("tunnelStatusText");
  const tunnelToggleBtn = $("tunnelToggleBtn");

  let ws = null;
  let lastQrSvg = "";
  let currentBaseUrl = "";
  let selectedKind = "lan";
  let lastState = null;

  function sendAction(payload) {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(payload));
    }
  }

  function formatAgo(ts) {
    if (!ts) return "never";
    const sec = Math.max(0, Math.floor(Date.now() / 1000 - ts));
    if (sec < 10) return "just now";
    if (sec < 60) return `${sec}s ago`;
    const min = Math.floor(sec / 60);
    if (min < 60) return `${min}m ago`;
    return `${Math.floor(min / 60)}h ago`;
  }

  function renderQrForKind(s) {
    const qrMap = s.qr_by_kind || {};
    const urlMap = s.url_by_kind || {};
    const availableKinds = Object.keys(qrMap);

    if (availableKinds.length > 1) {
      scopeTabs.classList.remove("hidden");
    } else {
      scopeTabs.classList.add("hidden");
    }

    if (!qrMap[selectedKind]) {
      selectedKind = availableKinds[0] || "lan";
    }

    scopeTabs.querySelectorAll("button").forEach((btn) => {
      const k = btn.dataset.kind;
      btn.disabled = !qrMap[k];
      btn.classList.toggle("active", k === selectedKind);
    });

    const svg = qrMap[selectedKind] || s.qr_svg || "";
    if (svg && svg !== lastQrSvg) {
      lastQrSvg = svg;
      qrBox.innerHTML = svg;
    }

    currentBaseUrl = urlMap[selectedKind] || (s.urls && s.urls[0]) || "";
    phoneUrlText.textContent = currentBaseUrl;
  }

  function renderState(s) {
    lastState = s;
    renderQrForKind(s);

    const pin = String(s.pin || "------");
    pinDisplay.textContent = `${pin.slice(0, 3)} ${pin.slice(3)}`;
    pinTimer.textContent = `${s.expires_in}s`;
    const pct = Math.max(0, Math.min(100, (s.expires_in / 120) * 100));
    pinProgress.style.width = `${pct}%`;

    if (s.locked_for > 0) {
      lockWarning.textContent = `Pairing locked for ${s.locked_for}s due to repeated invalid PIN attempts.`;
      lockWarning.classList.remove("hidden");
    } else {
      lockWarning.classList.add("hidden");
    }

    fingerprintVal.textContent = s.fingerprint || "--";
    viewOnlyToggle.checked = Boolean(s.view_only);
    if (autostartToggle) autostartToggle.checked = Boolean(s.autostart);

    // Tailscale status
    const ts = s.tailscale || {};
    if (ts.running) {
      tsBadge.className = "badge-online";
      tsBadge.textContent = "Ready";
      tsStatusText.textContent = ts.dns_name || ts.ipv4 || "Connected";
    } else if (ts.installed) {
      tsBadge.className = "badge-offline";
      tsBadge.textContent = "Stopped";
      tsStatusText.textContent = "Start Tailscale on PC & Phone";
    } else {
      tsBadge.className = "badge-offline";
      tsBadge.textContent = "Optional";
      tsStatusText.textContent = "Install Tailscale for private anywhere access";
    }

    // Tunnel status
    const tun = s.tunnel || {};
    if (tun.status === "running") {
      tunnelStatusText.textContent = tun.url || "Tunnel active";
      tunnelToggleBtn.textContent = "Stop";
      tunnelToggleBtn.disabled = false;
    } else if (tun.status === "starting") {
      tunnelStatusText.textContent = "Starting Cloudflare Quick Tunnel…";
      tunnelToggleBtn.textContent = "Starting…";
      tunnelToggleBtn.disabled = true;
    } else if (!tun.installed) {
      tunnelStatusText.textContent = "Install: winget install Cloudflare.cloudflared";
      tunnelToggleBtn.textContent = "Unavailable";
      tunnelToggleBtn.disabled = true;
    } else {
      tunnelStatusText.textContent = tun.error || "Zero-VPN HTTPS access";
      tunnelToggleBtn.textContent = "Enable";
      tunnelToggleBtn.disabled = false;
    }

    // Monitors
    monitorTags.innerHTML = "";
    for (const m of s.monitors || []) {
      const span = document.createElement("span");
      span.className = "tag";
      span.textContent = m.name;
      monitorTags.appendChild(span);
    }

    // Devices
    const devices = s.devices || [];
    revokeAllBtn.classList.toggle("hidden", devices.length === 0);
    deviceList.innerHTML = "";
    if (devices.length === 0) {
      const p = document.createElement("p");
      p.className = "empty";
      p.textContent = "No phones paired yet. Scan the QR code or open the URL on your phone.";
      deviceList.appendChild(p);
      return;
    }

    for (const d of devices) {
      const row = document.createElement("div");
      row.className = "device-row";

      const info = document.createElement("div");
      info.className = "device-info";

      const title = document.createElement("div");
      title.className = "device-title";
      const nameSpan = document.createElement("span");
      nameSpan.textContent = d.name;
      const badge = document.createElement("span");
      badge.className = d.online ? "badge-online" : "badge-offline";
      badge.textContent = d.online ? "Connected" : "Paired";
      title.append(nameSpan, badge);

      const meta = document.createElement("div");
      meta.className = "device-meta";
      meta.textContent = `${d.last_ip || "unknown IP"} · ${d.online ? "Live session" : `Last seen ${formatAgo(d.last_seen)}`}`;

      info.append(title, meta);

      const revokeBtn = document.createElement("button");
      revokeBtn.className = "ghost-btn danger";
      revokeBtn.type = "button";
      revokeBtn.textContent = "Revoke";
      revokeBtn.addEventListener("click", () => {
        sendAction({ action: "revoke_device", device_id: d.device_id });
      });

      row.append(info, revokeBtn);
      deviceList.appendChild(row);
    }
  }

  function connect() {
    ws = new WebSocket(`ws://${location.host}/ws`);
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "host_state") renderState(msg);
      } catch {}
    };
    ws.onclose = () => {
      setTimeout(connect, 1500);
    };
  }

  rotatePinBtn.addEventListener("click", () => sendAction({ action: "rotate_pin" }));
  revokeAllBtn.addEventListener("click", () => sendAction({ action: "revoke_all" }));
  viewOnlyToggle.addEventListener("change", () => {
    sendAction({ action: "set_view_only", enabled: viewOnlyToggle.checked });
  });
  if (autostartToggle) {
    autostartToggle.addEventListener("change", () => {
      sendAction({ action: "set_autostart", enabled: autostartToggle.checked });
    });
  }
  scopeTabs.querySelectorAll("button").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (btn.disabled) return;
      selectedKind = btn.dataset.kind;
      if (lastState) renderQrForKind(lastState);
    });
  });
  tunnelToggleBtn.addEventListener("click", () => {
    const running = lastState && lastState.tunnel && lastState.tunnel.status === "running";
    sendAction({ action: running ? "stop_tunnel" : "start_tunnel" });
  });
  copyUrlBtn.addEventListener("click", async () => {
    if (!currentBaseUrl) return;
    try {
      await navigator.clipboard.writeText(currentBaseUrl);
      copyUrlBtn.textContent = "Copied";
      setTimeout(() => {
        copyUrlBtn.textContent = "Copy";
      }, 1400);
    } catch {}
  });

  connect();
})();
