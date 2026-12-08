// DenkiBridge Frontend (uses strictly relative paths for HA Ingress compatibility)

const $ = (id) => document.getElementById(id);

function fmtNum(val, digits = 2) {
  if (val === null || val === undefined) return "--";
  return Number(val).toLocaleString("ja-JP", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function fmtTime(iso) {
  if (!iso) return "--";
  try {
    return new Date(iso).toLocaleString("ja-JP");
  } catch {
    return iso;
  }
}

function setPill(el, text, cls) {
  el.textContent = text;
  el.className = `pill ${cls}`;
}

function renderSnapshot(snap) {
  const wisun = snap.wisun || {};
  const mqtt = snap.mqtt || {};
  const reading = snap.reading || {};
  const info = snap.device_info || {};

  // App version
  const verEl = $("app-version");
  if (verEl && snap.version) {
    verEl.textContent = /^\d/.test(snap.version) ? `v${snap.version}` : snap.version;
  }

  // Status pills
  const stateMap = {
    connected: ["pill-ok", "接続中"],
    rate_limited: ["pill-warn", "送信制限中"],
    scanning: ["pill-warn", "スキャン中"],
    joining: ["pill-warn", "PANA認証中"],
    initializing: ["pill-warn", "初期化中"],
    reconnecting: ["pill-warn", "再接続中"],
    disconnected: ["pill-muted", "未接続"],
    error: ["pill-err", "エラー"],
  };
  const [wCls, wLabel] = stateMap[wisun.state] || ["pill-muted", wisun.state || "--"];
  setPill($("pill-wisun"), `Wi-SUN: ${wLabel}`, wCls);

  if (!mqtt.enabled) {
    setPill($("pill-mqtt"), "MQTT: スタンドアロン", "pill-muted");
  } else if (mqtt.connected) {
    setPill($("pill-mqtt"), "MQTT: 接続中", "pill-ok");
  } else {
    setPill($("pill-mqtt"), "MQTT: 未接続", "pill-err");
  }

  $("pill-mock").classList.toggle("hidden", !wisun.mock_mode);

  // Alert banner
  const alertEl = $("alert-box");
  if (wisun.last_error) {
    alertEl.textContent = `最新エラー: ${wisun.last_error}`;
    alertEl.classList.remove("hidden");
  } else {
    alertEl.classList.add("hidden");
  }

  // KPIs
  $("val-power").textContent =
    reading.instantaneous_power_w !== null && reading.instantaneous_power_w !== undefined
      ? Number(reading.instantaneous_power_w).toLocaleString("ja-JP")
      : "--";
  $("meta-updated").textContent = `最終更新: ${fmtTime(reading.timestamp)}`;

  $("val-current-r").textContent = fmtNum(reading.instantaneous_current_r_a, 1);
  $("val-current-t").textContent = fmtNum(reading.instantaneous_current_t_a, 1);
  $("val-normal").textContent = fmtNum(reading.cumulative_normal_kwh, 2);
  $("val-reverse").textContent = fmtNum(reading.cumulative_reverse_kwh, 2);

  if (reading.fixed_time_normal && reading.fixed_time_normal.kwh !== null) {
    $("meta-fixed-normal").textContent =
      `定時(0xEA): ${fmtNum(reading.fixed_time_normal.kwh, 2)} kWh (${reading.fixed_time_normal.timestamp || "--"})`;
  }
  if (reading.fixed_time_reverse && reading.fixed_time_reverse.kwh !== null) {
    $("meta-fixed-reverse").textContent =
      `定時(0xEB): ${fmtNum(reading.fixed_time_reverse.kwh, 2)} kWh (${reading.fixed_time_reverse.timestamp || "--"})`;
  }

  // Device info & diagnostics
  const verLabel = snap.version
    ? (/^\d/.test(snap.version) ? `v${snap.version}` : snap.version)
    : "--";
  const kvRows = [
    ["アプリ Version", verLabel],
    ["動作状態 (0x80)", info.operating_status || "--"],
    ["異常状態 (0x88)", info.fault_status || "--"],
    ["規格 Version (0x82)", info.standard_version || "--"],
    ["係数 (0xD3)", info.coefficient ?? 1],
    ["積算単位 (0xE1)", info.unit_kwh !== null && info.unit_kwh !== undefined ? `${info.unit_kwh} kWh` : "--"],
    ["有効桁数 (0xD7)", info.effective_digits ?? "--"],
    ["Wi-SUN FW / Ch", `${wisun.firmware_version || "--"} / Ch ${wisun.channel || "--"}`],
    ["取得回数 / エラー", `${wisun.total_polls ?? 0} 回 / ${wisun.total_errors ?? 0} 回 (再接続 ${wisun.reconnect_count ?? 0})`],
    ["MQTT ベース", mqtt.enabled ? `${mqtt.base_topic} (${mqtt.discovery_published ? "Discovery済" : "未配信"})` : "無効"],
  ];
  const dl = $("device-info-list");
  dl.innerHTML = kvRows
    .map(([k, v]) => `<dt>${k}</dt><dd>${String(v)}</dd>`)
    .join("");

  // Supported EPC badges
  const badges = $("epc-badges");
  const epcs = info.get_property_map || [];
  badges.innerHTML = epcs.length
    ? epcs.map((e) => `<span class="badge">${e}</span>`).join("")
    : `<span class="muted">未取得</span>`;

  // Raw properties table
  const tbody = $("raw-props-body");
  const raw = reading.raw_properties || {};
  const keys = Object.keys(raw).sort();
  if (keys.length === 0) {
    tbody.innerHTML = `<tr><td colspan="3" class="muted">データ待機中...</td></tr>`;
  } else {
    tbody.innerHTML = keys
      .map((k) => {
        const item = raw[k];
        const valStr =
          typeof item.value === "object" && item.value !== null
            ? JSON.stringify(item.value)
            : String(item.value ?? "--");
        return `<tr><td class="mono">${item.epc}</td><td>${item.name}</td><td class="mono">${valStr}</td></tr>`;
      })
      .join("");
  }

  // History chart (30-min delta bars from 0xE2)
  renderHistoryChart(snap.history_normal);
}

function renderHistoryChart(history) {
  const wrap = $("history-chart");
  if (!history || !Array.isArray(history.slots_kwh) || history.slots_kwh.length === 0) {
    wrap.innerHTML = `<p class="muted">履歴データ待機中...</p>`;
    return;
  }

  $("history-subtitle").textContent =
    `${history.day_offset}日前の30分差分 [kWh]（更新: ${fmtTime(history.updated_at)}）`;

  const slots = history.slots_kwh;
  const deltas = slots.map((v, i) => {
    if (v === null || i === 0 || slots[i - 1] === null) return null;
    const d = v - slots[i - 1];
    return d >= 0 ? Number(d.toFixed(3)) : null;
  });

  const valid = deltas.filter((d) => d !== null);
  const maxVal = Math.max(0.5, ...valid);
  const w = 720;
  const h = 175;
  const padL = 36;
  const padB = 24;
  const padT = 12;
  const chartW = w - padL - 10;
  const chartH = h - padT - padB;
  const barW = chartW / 48;

  let bars = "";
  for (let i = 0; i < 48; i++) {
    const d = deltas[i];
    const x = padL + i * barW;
    if (d !== null) {
      const bh = Math.max(2, (d / maxVal) * chartH);
      const y = padT + chartH - bh;
      const hh = String(Math.floor(i / 2)).padStart(2, "0");
      const mm = i % 2 === 0 ? "00" : "30";
      bars += `<rect x="${(x + 1).toFixed(1)}" y="${y.toFixed(1)}" width="${Math.max(2, barW - 2).toFixed(1)}" height="${bh.toFixed(1)}" rx="2" fill="var(--accent)"><title>${hh}:${mm} — ${d} kWh</title></rect>`;
    }
    if (i % 6 === 0) {
      const hh = String(Math.floor(i / 2)).padStart(2, "0");
      bars += `<text x="${x.toFixed(1)}" y="${h - 6}" font-size="10" fill="var(--muted)">${hh}:00</text>`;
    }
  }

  wrap.innerHTML = `
    <svg class="chart-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="30分毎電力量チャート">
      <line x1="${padL}" y1="${padT}" x2="${w - 10}" y2="${padT}" stroke="var(--border)" stroke-dasharray="3 3" />
      <line x1="${padL}" y1="${padT + chartH}" x2="${w - 10}" y2="${padT + chartH}" stroke="var(--border)" />
      <text x="2" y="${padT + 9}" font-size="10" fill="var(--muted)">${maxVal.toFixed(1)}</text>
      <text x="2" y="${padT + chartH}" font-size="10" fill="var(--muted)">0.0</text>
      ${bars}
    </svg>
  `;
}

async function fetchLogs() {
  try {
    const resp = await fetch("api/logs?limit=80");
    if (!resp.ok) return;
    const logs = await resp.json();
    const viewer = $("log-viewer");
    viewer.textContent = logs.length
      ? logs.map((l) => `${fmtTime(l.timestamp)} [${l.level}] ${l.logger}: ${l.message}`).join("\n")
      : "ログはまだありません。";
    viewer.scrollTop = viewer.scrollHeight;
  } catch {
    // ignore transient network errors
  }
}

async function runAction(url, button) {
  button.disabled = true;
  try {
    const resp = await fetch(url, { method: "POST" });
    if (resp.ok) {
      const snap = await resp.json();
      renderSnapshot(snap);
    }
  } finally {
    button.disabled = false;
    fetchLogs();
  }
}

function connectSSE() {
  const es = new EventSource("api/events");
  es.onmessage = (ev) => {
    try {
      renderSnapshot(JSON.parse(ev.data));
    } catch {
      // ignore parse errors
    }
  };
  es.onerror = () => {
    es.close();
    setTimeout(connectSSE, 5000);
  };
}

document.addEventListener("DOMContentLoaded", () => {
  $("btn-poll").addEventListener("click", (e) => runAction("api/actions/poll", e.target));
  $("btn-reconnect").addEventListener("click", (e) =>
    runAction("api/actions/reconnect?force_scan=false", e.target)
  );
  $("btn-fetch-history").addEventListener("click", (e) => {
    const day = $("day-offset").value;
    runAction(`api/actions/history/${day}`, e.target);
  });
  $("btn-refresh-logs").addEventListener("click", fetchLogs);

  connectSSE();
  fetchLogs();
  setInterval(fetchLogs, 15000);
});
