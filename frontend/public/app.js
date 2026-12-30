(function () {
  "use strict";

  var API_BASE = (function () {
    if (window.ETHUSD_API_BASE) return window.ETHUSD_API_BASE.replace(/\/+$/, "");
    var saved = "";
    try { saved = window.localStorage.getItem("ethusd_api_base") || ""; } catch (e) {}
    if (saved) return saved.replace(/\/+$/, "");
    // On localhost/127.0.0.1 default to same origin; on Vercel/remote require configuring backend URL
    var host = window.location.hostname;
    if (host === "localhost" || host === "127.0.0.1") {
      return window.location.protocol.indexOf("http") === 0 ? "" : "http://127.0.0.1:8000";
    }
    return "";
  })();
  var TOKEN_KEY = "ethusd_assistant_token";
  var DEFAULT_CHECKLIST = [
    ["ethusd_connected", "ETHUSD symbol connected", "AUTO"],
    ["mt5_active", "MT5 connection active", "AUTO"],
    ["market_data_available", "Market data available (fresh M5 + D1)", "AUTO"],
    ["ny_session_identified", "Correct New York session identified", "AUTO"],
    ["wat_conversion_verified", "Nigerian time (WAT) conversion verified", "AUTO"],
    ["or_calculated", "Opening range successfully calculated (6 x M5)", "AUTO"],
    ["adr_calculated", "Average daily range (ADR-14) calculated", "AUTO"],
    ["or_meets_min_width", "Opening range meets minimum width (>=25% ADR)", "AUTO"],
    ["spread_within_limit", "Spread within permitted limit (<=$3.00)", "AUTO"],
    ["sl_within_limit", "Stop-loss distance within permitted limit (<=2.5%)", "AUTO"],
    ["no_duplicate_breakout", "No duplicate breakout", "AUTO"],
    ["no_existing_position", "No existing strategy position", "AUTO"],
    ["daily_limit_ok", "Daily trade limit not reached", "AUTO"],
    ["news_restriction_checked", "Economic-news & holiday restriction checked", "AUTO"],
    ["trading_window_open", "Trading window still open (10:00-11:00 NY)", "AUTO"],
    ["signal_direction_confirmed", "Signal direction confirmed (closed M5 breakout)", "AUTO"],
    ["levels_calculated", "Entry, SL and TP calculated (~2R)", "AUTO"]
  ];

  var state = {
    token: window.localStorage.getItem(TOKEN_KEY) || "",
    backendOnline: false,
    dashboard: null,
    activeSignalId: null,
    ws: null
  };

  function el(id) {
    return document.getElementById(id);
  }

  function formatMoney(v) {
    if (v === null || v === undefined || isNaN(v)) return "\u2014";
    return "$" + Number(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function formatCountdown(seconds) {
    if (seconds <= 0) return "00:00:00 (Active / Passed)";
    var h = Math.floor(seconds / 3600);
    var m = Math.floor((seconds % 3600) / 60);
    var s = seconds % 60;
    return [h, m, s].map(function (n) { return (n < 10 ? "0" : "") + n; }).join(":");
  }

  // Exact IANA America/New_York offset in minutes using Intl (handles US DST/EST automatically)
  function getTzParts(date, timeZone) {
    var dtf = new Intl.DateTimeFormat("en-US", {
      timeZone: timeZone,
      hour12: false,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      weekday: "short"
    });
    var parts = dtf.formatToParts(date);
    var map = {};
    for (var i = 0; i < parts.length; i++) {
      map[parts[i].type] = parts[i].value;
    }
    return map;
  }

  function nyLocalToUtcDate(year, month, day, hour, minute) {
    var approx = new Date(Date.UTC(year, month - 1, day, hour + 5, minute, 0));
    var p = getTzParts(approx, "America/New_York");
    var nyAsUtc = Date.UTC(Number(p.year), Number(p.month) - 1, Number(p.day), Number(p.hour) % 24, Number(p.minute), Number(p.second));
    var offsetMs = approx.getTime() - nyAsUtc;
    return new Date(Date.UTC(year, month - 1, day, hour, minute, 0) + offsetMs);
  }

  function formatWatTime(date) {
    var p = getTzParts(date, "Africa/Lagos");
    return p.hour + ":" + p.minute + " WAT";
  }

  function isNyDstNow(now) {
    var jan = new Date(Date.UTC(now.getUTCFullYear(), 0, 15, 12, 0, 0));
    var jul = new Date(Date.UTC(now.getUTCFullYear(), 6, 15, 12, 0, 0));
    function offsetMin(d) {
      var p = getTzParts(d, "America/New_York");
      var asUtc = Date.UTC(Number(p.year), Number(p.month) - 1, Number(p.day), Number(p.hour) % 24, Number(p.minute), Number(p.second));
      return Math.round((d.getTime() - asUtc) / 60000);
    }
    return offsetMin(now) < Math.max(offsetMin(jan), offsetMin(jul));
  }

  function updateClockAndSchedule() {
    var now = new Date();
    var wat = getTzParts(now, "Africa/Lagos");
    var ny = getTzParts(now, "America/New_York");
    el("wat-clock").textContent = (wat.hour === "24" ? "00" : wat.hour) + ":" + wat.minute + ":" + wat.second + " WAT";
    el("wat-date").textContent = wat.weekday + ", " + wat.year + "-" + wat.month + "-" + wat.day + " (Africa/Lagos)";

    var dst = isNyDstNow(now);
    el("ny-dst-badge").textContent = dst ? "NY: EDT (UTC-4) -> WAT (+5h)" : "NY: EST (UTC-5) -> WAT (+6h)";

    var y = Number(ny.year), m = Number(ny.month), d = Number(ny.day);
    var orStart = nyLocalToUtcDate(y, m, d, 9, 30);
    var orEnd = nyLocalToUtcDate(y, m, d, 10, 0);
    var cutoff = nyLocalToUtcDate(y, m, d, 11, 0);
    var eod = nyLocalToUtcDate(y, m, d, 16, 0);

    el("m-or-start-wat").textContent = formatWatTime(orStart);
    el("m-or-end-wat").textContent = formatWatTime(orEnd);
    el("m-cutoff-wat").textContent = formatWatTime(cutoff);
    el("m-eod-wat").textContent = formatWatTime(eod);

    el("cd-or-start").textContent = formatCountdown(Math.floor((orStart - now) / 1000));
    el("cd-or-end").textContent = formatCountdown(Math.floor((orEnd - now) / 1000));
    el("cd-cutoff").textContent = formatCountdown(Math.floor((cutoff - now) / 1000));
    el("cd-eod").textContent = formatCountdown(Math.floor((eod - now) / 1000));

    if (!state.dashboard) {
      var stage = "WAITING FOR SESSION";
      if (ny.weekday === "Sat" || ny.weekday === "Sun") stage = "TRADING WINDOW CLOSED";
      else if (now >= orStart && now < orEnd) stage = "PREPARING";
      else if (now >= orEnd && now < cutoff) stage = "MONITORING MARKET";
      else if (now >= cutoff) stage = "TRADING WINDOW CLOSED";
      el("overall-stage-badge").textContent = stage;
    }
  }

  function showBanner(msg, type) {
    var b = el("global-banner");
    if (!msg) {
      b.classList.add("hidden");
      return;
    }
    b.textContent = msg;
    b.className = "banner " + (type || "");
  }

  function renderOfflineChecklist() {
    var ul = el("checklist-list");
    ul.innerHTML = "";
    var confirmed = 0;
    for (var i = 0; i < DEFAULT_CHECKLIST.length; i++) {
      var key = DEFAULT_CHECKLIST[i][0];
      var label = DEFAULT_CHECKLIST[i][1];
      var isVerifiedLocal = key === "ny_session_identified" || key === "wat_conversion_verified";
      if (isVerifiedLocal) confirmed++;
      var li = document.createElement("li");
      li.className = "check-row" + (isVerifiedLocal ? " confirmed" : "");
      var ev = isVerifiedLocal ? "Verified via IANA America/New_York <-> Africa/Lagos engine." : "Backend/MT5 disconnected — cannot verify.";
      li.innerHTML =
        '<div class="check-left">' +
        '<span class="check-icon">' + (isVerifiedLocal ? "&#10003;" : "&bull;") + "</span>" +
        '<div><div class="check-title">' + (i + 1) + ". " + label + '</div><div class="check-ev">' + ev + "</div></div>" +
        "</div>" +
        '<span class="badge ' + (isVerifiedLocal ? "badge-ok" : "badge-neutral") + '">' + (isVerifiedLocal ? "CONFIRMED" : "PENDING") + "</span>";
      ul.appendChild(li);
    }
    var pct = Math.round((confirmed / DEFAULT_CHECKLIST.length) * 100);
    el("checklist-pct").textContent = pct + "%";
    el("checklist-counts").textContent = confirmed + "/" + DEFAULT_CHECKLIST.length + " confirmed";
    el("checklist-bar").style.width = pct + "%";
  }

  function renderDashboard(snap) {
    state.dashboard = snap;
    el("overall-stage-badge").textContent = snap.overall_status || "WAITING FOR SESSION";

    var mt5Connected = !!(snap.mt5 && snap.mt5.connected);
    var mkt = snap.market || {};
    var spotLive = !!(mkt.feed_source && mkt.bid && mkt.ask);
    el("mt5-status-text").textContent = "MT5: " + (mt5Connected ? "CONNECTED (READ-ONLY)" : "DISCONNECTED");
    el("mt5-status-dot").className = "dot " + (mt5Connected ? "ok" : (spotLive ? "warn" : "err"));
    el("feed-badge").textContent = mt5Connected ? "LIVE MT5 (READ-ONLY)" : (spotLive ? "SPOT REF (LIVE)" : "DISCONNECTED");
    el("feed-badge").className = "badge " + (mt5Connected ? "badge-ok" : (spotLive ? "badge-warn" : "badge-danger"));
    el("journal-sync-status").textContent = mt5Connected ? ("Connected • Last sync: " + (snap.mt5.last_sync_wat || "Now")) : "Disconnected (read-only)";

    el("mkt-price").textContent = (mkt.bid && mkt.ask) ? (formatMoney(mkt.bid) + " / " + formatMoney(mkt.ask)) : "\u2014 / \u2014";
    el("mkt-spread").textContent = mkt.spread_usd !== null && mkt.spread_usd !== undefined ? formatMoney(mkt.spread_usd) : "\u2014";
    el("mkt-orh").textContent = mkt.or_high !== null && mkt.or_high !== undefined ? formatMoney(mkt.or_high) : "\u2014";
    el("mkt-orl").textContent = mkt.or_low !== null && mkt.or_low !== undefined ? formatMoney(mkt.or_low) : "\u2014";
    el("mkt-adr").textContent = mkt.adr_14 !== null && mkt.adr_14 !== undefined ? formatMoney(mkt.adr_14) : "\u2014";
    el("mkt-ratio").textContent = mkt.or_adr_ratio_pct !== null && mkt.or_adr_ratio_pct !== undefined ? (mkt.or_adr_ratio_pct + "%") : "\u2014";
    el("mkt-breakout-status").textContent = mkt.breakout_status || "Awaiting live market data.";
    el("last-tick-wat").textContent = mkt.last_tick_wat || "Never";
    el("market-status-line").textContent = "Market status: " + (mkt.breakout_status || "Awaiting MT5 data.");

    // Checklist
    var cl = snap.checklist;
    if (cl && cl.items) {
      var ul = el("checklist-list");
      ul.innerHTML = "";
      for (var i = 0; i < cl.items.length; i++) {
        var item = cl.items[i];
        var cls = item.status === "CONFIRMED" ? "confirmed" : (item.status === "FAILED" ? "failed" : "");
        var bcls = item.status === "CONFIRMED" ? "badge-ok" : (item.status === "FAILED" ? "badge-danger" : "badge-neutral");
        var icon = item.status === "CONFIRMED" ? "&#10003;" : (item.status === "FAILED" ? "!" : "&bull;");
        var li = document.createElement("li");
        li.className = "check-row " + cls;
        li.innerHTML =
          '<div class="check-left">' +
          '<span class="check-icon">' + icon + "</span>" +
          '<div><div class="check-title">' + item.item_order + ". " + item.label + '</div><div class="check-ev">' + (item.evidence || "") + "</div></div>" +
          "</div>" +
          '<span class="badge ' + bcls + '">' + item.status + "</span>";
        ul.appendChild(li);
      }
      el("checklist-pct").textContent = cl.completion_pct + "%";
      el("checklist-counts").textContent = cl.confirmed + "/" + cl.total + " confirmed";
      el("checklist-bar").style.width = cl.completion_pct + "%";
    }

    // Active Signal
    var sig = snap.active_signal;
    if (sig) {
      state.activeSignalId = sig.signal_id;
      el("signal-empty").classList.add("hidden");
      el("signal-body").classList.remove("hidden");
      el("sig-status-badge").textContent = sig.status;
      el("sig-status-badge").className = "badge " + (sig.status === "APPROVED" ? "badge-ok" : (sig.status === "REJECTED" || sig.status === "EXPIRED" ? "badge-danger" : "badge-warn"));
      el("sig-direction").textContent = sig.direction;
      el("sig-direction").className = "dir-chip " + (sig.direction === "SELL" ? "sell" : "");
      el("sig-id").textContent = sig.signal_id;
      el("sig-entry").textContent = formatMoney(sig.entry_price);
      el("sig-sl").textContent = formatMoney(sig.stop_loss);
      el("sig-tp").textContent = formatMoney(sig.take_profit);
      el("sig-rr").textContent = "~" + sig.risk_reward + "R";
      el("sig-time").textContent = sig.created_at_wat || sig.created_at_utc;
      el("sig-expiry").textContent = sig.expires_at_wat || sig.expires_at_utc;
      var locked = sig.status !== "PENDING_APPROVAL";
      el("sig-approve-btn").disabled = locked;
      el("sig-reject-btn").disabled = locked;
    } else {
      state.activeSignalId = null;
      el("signal-empty").classList.remove("hidden");
      el("signal-body").classList.add("hidden");
      el("sig-status-badge").textContent = "NO SIGNAL";
      el("sig-status-badge").className = "badge badge-neutral";
    }

    // Channels
    var n = snap.notifications || {};
    function setBadge(id, info) {
      var st = (info && info.status) || "NOT_CONFIGURED";
      el(id).textContent = st.replace("_", " ");
      el(id).className = "badge " + (st === "CONNECTED" ? "badge-ok" : "badge-neutral");
    }
    setBadge("tg-badge", n.telegram);
    setBadge("wa-badge", n.whatsapp);
  }

  function apiFetch(path, opts) {
    opts = opts || {};
    opts.headers = opts.headers || {};
    if (state.token) opts.headers["Authorization"] = "Bearer " + state.token;
    if (opts.body && !opts.headers["Content-Type"]) opts.headers["Content-Type"] = "application/json";
    return fetch(API_BASE + path, opts);
  }

  function loadJournal() {
    if (!state.backendOnline || !state.token) return;
    var period = el("journal-period").value;
    apiFetch("/api/journal/summary?period=" + period)
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (sum) {
        if (!sum) return;
        el("sum-trades").textContent = sum.total_trades;
        el("sum-wl").textContent = sum.winning_trades + " / " + sum.losing_trades;
        el("sum-wr").textContent = sum.win_rate_pct !== null ? (sum.win_rate_pct + "%") : "\u2014";
        el("sum-net").textContent = formatMoney(sum.net_result);
        el("sum-comp").textContent = sum.strategy_compliance_pct !== null ? (sum.strategy_compliance_pct + "%") : "\u2014";
      });

    apiFetch("/api/journal/trades?limit=20")
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        var tbody = el("journal-tbody");
        if (!data || !data.items || !data.items.length) {
          tbody.innerHTML = '<tr><td colspan="7" class="empty-cell">No verified MT5 trades recorded yet.</td></tr>';
          return;
        }
        tbody.innerHTML = "";
        data.items.forEach(function (t) {
          var tr = document.createElement("tr");
          var pnlCls = t.profit_loss > 0 ? "text-ok" : (t.profit_loss < 0 ? "text-danger" : "");
          tr.innerHTML =
            '<td class="mono small">' + (t.opened_at_wat || t.opened_at_utc) + "</td>" +
            "<td><strong>" + t.direction + "</strong></td>" +
            '<td class="mono small">' + formatMoney(t.entry_price) + " / " + formatMoney(t.exit_price) + "</td>" +
            '<td class="mono">' + t.lot_size + "</td>" +
            '<td class="mono ' + pnlCls + '">' + formatMoney(t.profit_loss) + "</td>" +
            '<td><span class="badge badge-neutral">' + t.match_type + "</span></td>" +
            '<td class="small">' + (t.notes || "\u2014") + "</td>";
          tbody.appendChild(tr);
        });
      });
  }

  function loadReminders() {
    if (!state.backendOnline || !state.token) return;
    apiFetch("/api/calendar/reminders")
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (!data) return;
        var st = (data.integration && data.integration.status) || "NOT_CONFIGURED";
        el("gcal-badge").textContent = st.replace("_", " ");
        el("gcal-badge").className = "badge " + (st === "CONNECTED" ? "badge-ok" : "badge-neutral");

        var ul = el("reminders-list");
        ul.innerHTML = "";
        (data.reminders || []).forEach(function (rem) {
          var li = document.createElement("li");
          li.className = "reminder-item";
          var chk = document.createElement("input");
          chk.type = "checkbox";
          chk.checked = !!rem.enabled;
          chk.addEventListener("change", function () {
            apiFetch("/api/calendar/reminders/toggle", {
              method: "POST",
              body: JSON.stringify({ event_key: rem.event_key, enabled: chk.checked })
            });
          });
          var lbl = document.createElement("span");
          lbl.innerHTML = "<strong>" + rem.starts_at_wat + "</strong> &mdash; " + rem.title;
          li.appendChild(lbl);
          li.appendChild(chk);
          ul.appendChild(li);
        });
      });
  }

  function loadEconomicEvents() {
    if (!state.backendOnline || !state.token) {
      el("econ-tbody").innerHTML = '<tr><td colspan="5" class="empty-cell">Connect backend to manage economic exclusions.</td></tr>';
      return;
    }
    apiFetch("/api/economic-calendar")
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        var tbody = el("econ-tbody");
        tbody.innerHTML = "";
        (data && data.items || []).forEach(function (ev) {
          var tr = document.createElement("tr");
          tr.innerHTML =
            '<td class="mono">' + ev.event_date + "</td>" +
            '<td><span class="badge badge-neutral">' + ev.event_type + "</span></td>" +
            "<td>" + ev.title + "</td>" +
            '<td><span class="badge ' + (ev.is_verified ? "badge-ok" : "badge-warn") + '">' + (ev.is_verified ? "VERIFIED" : "UNVERIFIED") + "</span></td>" +
            '<td><button class="btn btn-ghost btn-sm" data-verify="' + ev.id + '" data-cur="' + ev.is_verified + '">' + (ev.is_verified ? "Unverify" : "Verify") + '</button> <button class="btn btn-ghost btn-sm" data-del="' + ev.id + '">Delete</button></td>';
          tbody.appendChild(tr);
        });
        tbody.querySelectorAll("[data-verify]").forEach(function (btn) {
          btn.addEventListener("click", function () {
            var id = btn.getAttribute("data-verify");
            var cur = btn.getAttribute("data-cur") === "1";
            apiFetch("/api/economic-calendar/" + id, {
              method: "PATCH",
              body: JSON.stringify({ is_verified: !cur })
            }).then(loadEconomicEvents);
          });
        });
        tbody.querySelectorAll("[data-del]").forEach(function (btn) {
          btn.addEventListener("click", function () {
            apiFetch("/api/economic-calendar/" + btn.getAttribute("data-del"), { method: "DELETE" }).then(loadEconomicEvents);
          });
        });
      });
  }

  function connectWebSocket() {
    if (!state.backendOnline || state.ws) return;
    // Skip persistent WebSocket on Vercel serverless hosting (use Refresh button instead)
    if (window.location.hostname.indexOf("vercel.app") !== -1 && !API_BASE) return;
    try {
      var wsBase;
      if (API_BASE && API_BASE.indexOf("http") === 0) {
        wsBase = API_BASE.replace(/^https:/, "wss:").replace(/^http:/, "ws:");
      } else {
        var proto = window.location.protocol === "https:" ? "wss://" : "ws://";
        var host = window.location.protocol.indexOf("http") === 0 ? window.location.host : "127.0.0.1:8000";
        wsBase = proto + host;
      }
      var ws = new WebSocket(wsBase + "/ws/live");
      ws.onmessage = function (ev) {
        try {
          var msg = JSON.parse(ev.data);
          if (msg.type === "state_update" && msg.data) renderDashboard(msg.data);
        } catch (e) {}
      };
      ws.onclose = function () { state.ws = null; };
      state.ws = ws;
    } catch (e) {}
  }

  function fetchDashboard() {
    if (!state.token) {
      el("auth-modal").classList.remove("hidden");
      return;
    }
    apiFetch("/api/dashboard")
      .then(function (r) {
        if (r.status === 401) {
          state.token = "";
          window.localStorage.removeItem(TOKEN_KEY);
          el("auth-modal").classList.remove("hidden");
          return null;
        }
        return r.ok ? r.json() : null;
      })
      .then(function (snap) {
        if (!snap) return;
        el("auth-modal").classList.add("hidden");
        renderDashboard(snap);
        loadJournal();
        loadReminders();
        connectWebSocket();
      });
  }

  function probeBackend() {
    fetch(API_BASE + "/api/health")
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (data && data.status === "ok") {
          state.backendOnline = true;
          el("api-status-text").textContent = "BACKEND: ONLINE";
          el("api-status-dot").className = "dot ok";
          showBanner("", "");
          fetchDashboard();
        } else {
          throw new Error("offline");
        }
      })
      .catch(function () {
        state.backendOnline = false;
        el("api-status-text").textContent = "BACKEND: OFFLINE";
        el("api-status-dot").className = "dot warn";
        el("mt5-status-text").textContent = "MT5: DISCONNECTED";
        el("mt5-status-dot").className = "dot err";
        showBanner("Backend API is not running on http://127.0.0.1:8000. Live Nigerian-time schedule and countdowns are active; MT5, signals, and journal sync require starting the FastAPI server.", "");
        renderOfflineChecklist();
      });
  }

  // Event bindings
  el("login-form").addEventListener("submit", function (e) {
    e.preventDefault();
    el("login-error").classList.add("hidden");
    fetch(API_BASE + "/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: el("login-username").value.trim(),
        password: el("login-password").value
      })
    })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, body: j }; }); })
      .then(function (res) {
        if (!res.ok) {
          el("login-error").textContent = res.body.detail || "Login failed.";
          el("login-error").classList.remove("hidden");
          return;
        }
        state.token = res.body.access_token;
        window.localStorage.setItem(TOKEN_KEY, state.token);
        fetchDashboard();
      })
      .catch(function () {
        el("login-error").textContent = "Cannot reach backend API.";
        el("login-error").classList.remove("hidden");
      });
  });

  el("login-offline-btn").addEventListener("click", function () {
    el("auth-modal").classList.add("hidden");
    renderOfflineChecklist();
  });

  el("refresh-btn").addEventListener("click", function () {
    if (state.backendOnline && state.token) {
      apiFetch("/api/monitor/refresh", { method: "POST" }).then(fetchDashboard);
    } else {
      probeBackend();
    }
  });

  function sendSignalDecision(decision) {
    if (!state.activeSignalId) return;
    apiFetch("/api/signals/" + state.activeSignalId + "/decision", {
      method: "POST",
      body: JSON.stringify({ decision: decision })
    })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, body: j }; }); })
      .then(function (res) {
        if (!res.ok) {
          showBanner(res.body.detail || "Unable to record decision.", "error");
          return;
        }
        showBanner(res.body.notice || "Decision recorded.", "ok");
        fetchDashboard();
      });
  }

  el("sig-approve-btn").addEventListener("click", function () { sendSignalDecision("APPROVE"); });
  el("sig-reject-btn").addEventListener("click", function () { sendSignalDecision("REJECT"); });

  el("journal-period").addEventListener("change", loadJournal);
  el("journal-sync-btn").addEventListener("click", function () {
    if (!state.backendOnline || !state.token) {
      showBanner("Start the backend server and connect MT5 to synchronize trade history.", "error");
      return;
    }
    apiFetch("/api/journal/sync", { method: "POST" })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        showBanner(data.message || "Sync complete.", data.synced ? "ok" : "");
        loadJournal();
      });
  });

  el("open-econ-btn").addEventListener("click", function () {
    el("econ-modal").classList.remove("hidden");
    loadEconomicEvents();
  });
  el("econ-close-btn").addEventListener("click", function () {
    el("econ-modal").classList.add("hidden");
  });
  el("econ-add-form").addEventListener("submit", function (e) {
    e.preventDefault();
    if (!state.backendOnline || !state.token) return;
    apiFetch("/api/economic-calendar", {
      method: "POST",
      body: JSON.stringify({
        event_date: el("econ-date").value,
        event_type: el("econ-type").value,
        title: el("econ-event-title").value.trim(),
        is_verified: true
      })
    })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, body: j }; }); })
      .then(function (res) {
        var msg = el("econ-status-msg");
        msg.classList.remove("hidden");
        if (!res.ok) {
          msg.className = "inline-alert error";
          msg.textContent = res.body.detail || "Failed to add date.";
          return;
        }
        msg.className = "inline-alert";
        msg.textContent = "Exclusion date saved.";
        el("econ-event-title").value = "";
        loadEconomicEvents();
      });
  });

  function toIcsTs(d) {
    return d.toISOString().replace(/[-:]/g, "").replace(/\.\d{3}Z$/, "Z");
  }

  function buildLocalIcs(daysAhead) {
    var now = new Date();
    var dtstamp = toIcsTs(now);
    var lines = [
      "BEGIN:VCALENDAR",
      "VERSION:2.0",
      "PRODID:-//ETHUSD Trading Assistant//WAT Schedule//EN",
      "CALSCALE:GREGORIAN",
      "METHOD:PUBLISH",
      "X-WR-CALNAME:ETHUSD Trading Schedule (WAT)",
      "X-WR-TIMEZONE:Africa/Lagos"
    ];
    for (var offset = 0; offset < (daysAhead || 30); offset++) {
      var ref = new Date(now.getTime() + offset * 86400000);
      var ny = getTzParts(ref, "America/New_York");
      if (ny.weekday === "Sat" || ny.weekday === "Sun") continue;
      var y = Number(ny.year), m = Number(ny.month), d = Number(ny.day);
      var dStr = ny.year + "-" + ny.month + "-" + ny.day;
      var orStart = nyLocalToUtcDate(y, m, d, 9, 30);
      var orEnd = nyLocalToUtcDate(y, m, d, 10, 0);
      var cutoff = nyLocalToUtcDate(y, m, d, 11, 0);
      var eod = nyLocalToUtcDate(y, m, d, 16, 0);
      var specs = [
        ["prep", "ETHUSD Daily Trading Preparation", new Date(orStart.getTime() - 30 * 60000), orStart, 10],
        ["or_start", "ETHUSD Opening Range Begins (09:30 NY)", orStart, new Date(orStart.getTime() + 5 * 60000), 5],
        ["or_end", "ETHUSD Entry Window Opens (10:00 NY)", orEnd, new Date(orEnd.getTime() + 5 * 60000), 5],
        ["entry_cutoff", "ETHUSD Trading Entry Cutoff (11:00 NY)", cutoff, new Date(cutoff.getTime() + 5 * 60000), 10],
        ["eod_close", "ETHUSD Mandatory Position Close (16:00 NY)", eod, new Date(eod.getTime() + 5 * 60000), 15]
      ];
      if (ny.weekday === "Fri") {
        specs.push(["weekly_review", "ETHUSD Weekly Trading Journal Review", new Date(eod.getTime() + 30 * 60000), new Date(eod.getTime() + 60 * 60000), 15]);
      }
      for (var i = 0; i < specs.length; i++) {
        var s = specs[i];
        var watLbl = formatWatTime(s[2]);
        lines.push(
          "BEGIN:VEVENT",
          "UID:ethusd-" + dStr + "-" + s[0] + "@ethusd-trading-assistant",
          "DTSTAMP:" + dtstamp,
          "DTSTART:" + toIcsTs(s[2]),
          "DTEND:" + toIcsTs(s[3]),
          "SUMMARY:" + s[1],
          "DESCRIPTION:Nigerian Time: " + watLbl + "\\nMode: Manual execution in MT5 only.",
          "BEGIN:VALARM",
          "ACTION:DISPLAY",
          "TRIGGER:-PT" + s[4] + "M",
          "DESCRIPTION:Reminder: " + s[1] + " (" + watLbl + ")",
          "END:VALARM",
          "BEGIN:VALARM",
          "ACTION:DISPLAY",
          "TRIGGER:-PT1M",
          "DESCRIPTION:Starting now: " + s[1],
          "END:VALARM",
          "END:VEVENT"
        );
      }
    }
    lines.push("END:VCALENDAR");
    return lines.join("\r\n") + "\r\n";
  }

  function triggerIcsDownload(content) {
    var blob = new Blob([content], { type: "text/calendar;charset=utf-8" });
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = "ethusd-trading-schedule.ics";
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  }

  el("download-ics-btn").addEventListener("click", function () {
    if (state.backendOnline) {
      fetch(API_BASE + "/api/calendar/ics?days=30")
        .then(function (r) { if (!r.ok) throw new Error("ics"); return r.text(); })
        .then(function (txt) {
          triggerIcsDownload(txt);
          showBanner("Downloaded ethusd-trading-schedule.ics with built-in WAT alarms. Import it into Google Calendar or subscribe to /api/calendar/ics.", "ok");
        })
        .catch(function () {
          triggerIcsDownload(buildLocalIcs(30));
          showBanner("Downloaded ethusd-trading-schedule.ics (30 days with built-in WAT alarms).", "ok");
        });
    } else {
      triggerIcsDownload(buildLocalIcs(30));
      showBanner("Downloaded ethusd-trading-schedule.ics (30 days with built-in WAT alarms).", "ok");
    }
  });

  // Boot
  updateClockAndSchedule();
  window.setInterval(updateClockAndSchedule, 1000);
  renderOfflineChecklist();
  probeBackend();
})();
