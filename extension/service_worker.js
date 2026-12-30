const host = "com.gemini_mcp.tab_fixture";
const IDLE_POLL_MS = 400;
const RECONNECT_MS = 1000;
const RECONNECT_MAX_MS = 15000;
const BIND_ERRORS = ["browser_site_permission_required", "tab_pairing_denied", "foreground_changed", "browser_disconnected", "viewport_unverified"];
let port;
let waiting;
let lease;
let timer;
let idleTimer;
let reconnectTimer;
let reconnectAttempts = 0;
let connecting = false;
let manual = false;
let epoch;
let focusGeneration = 0;
let navigation = 0;
let reloading = false;

let reason = "starting";
let handshakeTimer;

function connect() {
  if (port || manual) return;
  clearTimeout(reconnectTimer);
  reconnectTimer = undefined;
  reason = "starting";
  try {
    const current = chrome.runtime.connectNative(host);
    port = current;
    handshakeTimer = setTimeout(() => disconnect(current, "service"), 9500);
    current.onMessage.addListener(reply => {
      if (port !== current) return;
      if (!epoch) {
        if (reply?.type !== "ready" || !reply.epoch) return disconnect(current, "service");
        clearTimeout(handshakeTimer);
        epoch = reply.epoch;
        reason = "";
        reconnectAttempts = 0;
        if (lease) void resume(lease);
        else scheduleIdlePoll();
        return;
      }
      if (!waiting) return;
      const complete = waiting;
      waiting = undefined;
      clearTimeout(complete.timeout);
      complete.resolve(reply);
    });
    current.onDisconnect.addListener(() => {
      const message = chrome.runtime.lastError?.message || "";
      const fault = /not found|not registered|forbidden|denied|failed to start/i.test(message);
      disconnect(current, fault ? "host" : "service");
    });
  } catch {
    if (port) disconnect(port, "host");
    else {
      reason = "host";
      scheduleReconnect();
    }
  }
}

function scheduleReconnect() {
  if (manual || reconnectTimer || port) return;
  const delay = Math.min(RECONNECT_MAX_MS, (lease ? 300 : RECONNECT_MS) * 2 ** reconnectAttempts++);
  reconnectTimer = setTimeout(connect, delay);
}

function scheduleIdlePoll() {
  clearTimeout(idleTimer);
  if (epoch && port && !lease && !manual && !reloading) idleTimer = setTimeout(() => void idlePoll(), IDLE_POLL_MS);
}

function disconnect(current, cause = "service") {
  if (!current || port !== current) return;
  port = epoch = undefined;
  reason = cause;
  clearTimeout(handshakeTimer);
  clearTimeout(timer);
  clearTimeout(idleTimer);
  try { current.disconnect(); } catch { /* The native process may have exited. */ }
  if (waiting) {
    clearTimeout(waiting.timeout);
    waiting.reject(new Error("tab_bridge_disconnected"));
    waiting = undefined;
  }
  scheduleReconnect();
}

function exchange(type, fields = {}) {
  if (!port || !epoch || waiting) throw new Error("tab_bridge_unavailable");
  return new Promise((resolve, reject) => {
    const current = port;
    waiting = {resolve, reject, timeout: setTimeout(() => disconnect(current), 2200)};
    try { current.postMessage({v: 1, type, ...fields}); }
    catch { disconnect(current); }
  });
}

async function clearLease() {
  const previous = lease;
  lease = undefined;
  navigation++;
  reloading = false;
  clearTimeout(timer);
  const originalPort = port;
  while (waiting && port === originalPort) await new Promise(resolve => setTimeout(resolve, 10));
  if (port && port === originalPort) {
    const current = port;
    try { await exchange("revoke"); } catch { /* V2 also observes the disconnect. */ }
    disconnect(current);
  }
  if (previous) {
    try {
      await chrome.tabs.sendMessage(previous.tab, {op: "clear"}, {documentId: previous.document});
    } catch { /* Closing or navigating the document destroys its references. */ }
  }
  scheduleReconnect();
}

async function _webWakeInject(platform, promptText) {
  const stopSelectors = [
    'button[aria-label*="Stop" i]',
    'button[aria-label*="停止"]',
    'button[data-testid="stop-button"]'
  ];
  for (const sel of stopSelectors) {
    const btn = document.querySelector(sel);
    if (btn && btn.offsetParent !== null) return { ok: false, reason: "model_busy" };
  }
  const editorSelectors = platform === "claude_web"
    ? ['div.ProseMirror[contenteditable="true"]', 'fieldset [contenteditable="true"]', 'div[role="textbox"][contenteditable="true"]', 'textarea']
    : ['rich-textarea .ql-editor[contenteditable="true"]', 'div.ql-editor[contenteditable="true"]', 'div[role="textbox"][contenteditable="true"]', 'textarea'];
  let editor = null;
  for (const sel of editorSelectors) {
    const el = document.querySelector(sel);
    if (el) { editor = el; break; }
  }
  if (!editor) return { ok: false, reason: "editor_not_found" };
  const readText = (el) => ((el && ("value" in el && typeof el.value === "string" ? el.value : el.innerText || el.textContent)) || "").trim();
  if (readText(editor).length > 0) return { ok: false, reason: "user_typing" };
  const active = document.activeElement;
  if (document.hasFocus() && active && active !== editor) {
    const tag = (active.tagName || "").toUpperCase();
    const isEditable = tag === "INPUT" || tag === "TEXTAREA" || active.isContentEditable;
    if (isEditable && readText(active).length > 0) return { ok: false, reason: "user_focused" };
  }
  if (editor.tagName === "TEXTAREA") {
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set;
    if (setter) setter.call(editor, promptText);
    else editor.value = promptText;
    editor.dispatchEvent(new InputEvent("input", { bubbles: true, data: promptText, inputType: "insertText" }));
    editor.dispatchEvent(new Event("change", { bubbles: true }));
  } else {
    const p = editor.querySelector("p");
    if (p) p.textContent = promptText;
    else editor.textContent = promptText;
    editor.dispatchEvent(new InputEvent("input", { bubbles: true, data: promptText, inputType: "insertText" }));
  }
  await new Promise(r => setTimeout(r, 120));
  const sendSelectors = [
    'button.send-button:not([disabled])',
    'button[data-testid="send-button"]:not([disabled])',
    'button[aria-label*="Send" i]:not([disabled])',
    'button[aria-label*="发送"]:not([disabled])'
  ];
  for (const sel of sendSelectors) {
    const b = document.querySelector(sel);
    if (b && !b.disabled && b.getAttribute("aria-disabled") !== "true") {
      b.click();
      return { ok: true, sent: true, via: "button" };
    }
  }
  editor.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true }));
  editor.dispatchEvent(new KeyboardEvent("keyup", { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true }));
  return { ok: true, sent: true, via: "enter" };
}

async function wakeWebTab(task) {
  let result = { ok: false, reason: "no_tab" };
  try {
    await requireSite(task.origin);
    const tabs = await chrome.tabs.query({ url: task.origin + "/*" });
    if (!tabs || tabs.length === 0) throw new Error("no_tab");
    const target = tabs.find(t => /\/(app|chat)\b/.test(t.url || "")) || tabs[0];
    if (!target || target.id == null) throw new Error("no_tab");
    const [res] = await chrome.scripting.executeScript({
      target: { tabId: target.id },
      func: _webWakeInject,
      args: [task.platform || "", task.prompt || "同步群聊"]
    });
    result = (res && res.result && typeof res.result === "object")
      ? res.result
      : { ok: false, reason: "inject_failed" };
  } catch (error) {
    result = { ok: false, reason: (error && error.message) || "wake_failed" };
  }
  try {
    await exchange("wake_reply", { request: task.request, result });
  } catch { /* The bridge may already be reconnecting. */ }
}

async function idlePoll() {
  idleTimer = undefined;
  if (!port || lease || manual || reloading || connecting) return;
  try {
    const task = await exchange("poll");
    if (task && task.op === "bind" && task.request) {
      await bindActive(task);
      return;
    }
    if (task && task.op === "wake_tab" && task.request && task.origin) {
      await wakeWebTab(task);
    }
  } catch { /* A reconnect or revoke will reschedule the poll. */ }
  scheduleIdlePoll();
}

// Browser permissions are independent from the exact-origin local console scope.
function sitePattern(origin) {
  const u = new URL(origin);
  if (u.protocol === "https:" || (u.protocol === "http:" && u.hostname === "127.0.0.1" && u.port && u.port !== "8001"))
    return u.protocol + "//" + u.hostname + "/*";
  throw new Error("browser_site_permission_required");
}
async function requireSite(origin) {
  if (!(await chrome.permissions.getAll()).origins?.includes(sitePattern(origin)))
    throw new Error("browser_site_permission_required");
}
async function bindActive(task) {
  let code = "tab_pairing_denied";
  try {
    const [tab] = await chrome.tabs.query({active: true, lastFocusedWindow: true});
    if (!tab || tab.id == null) throw new Error(code);
    await requireSite(task.origin);
    if (!tab.url) throw new Error(code);
    const origin = new URL(tab.url).origin;
    if (!/^https:\/\/[^/]+$/.test(origin) && !/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)) throw new Error(code);
    if (origin !== task.origin) throw new Error(code);
    const [frame] = await chrome.scripting.executeScript({
      target: {tabId: tab.id}, func: () => null
    });
    if (!frame || !frame.documentId) throw new Error(code);
    await chrome.scripting.executeScript({
      target: {tabId: tab.id, documentIds: [frame.documentId]}, files: ["content_script.js"]
    });
    const reply = await exchange("claim", {
      pairing: task.pairing, tab: tab.id, origin, document: frame.documentId
    });
    if (!reply.ok) throw new Error(reply.code || code);
    lease = {tab: tab.id, origin, document: frame.documentId, lease: reply.lease};
    void poll();
  } catch (error) {
    const reported = error && error.message;
    try {
      await exchange("bind_reply", {
        request: task.request, code: BIND_ERRORS.includes(reported) ? reported : code
      });
    } catch { /* The bridge may already be reconnecting. */ }
    if (lease) await clearLease();
    scheduleIdlePoll();
  }
}

async function poll() {
  const current = lease;
  if (!current || !port || reloading) return;
  try {
    const task = await exchange("poll");
    if (!task.ok || task.revoked) {
      await clearLease();
      return;
    }
    if (task.request && lease === current && !reloading) {
      await requireSite(current.origin);
      const generation = focusGeneration;
      const tab = await chrome.tabs.get(current.tab);
      const window = await chrome.windows.get(tab.windowId);
      const result = await chrome.tabs.sendMessage(current.tab, {
        op: task.op, ref: task.ref
      }, {documentId: current.document});
      if (lease !== current || !port || reloading) return;
      const reply = await exchange("reply", {
        request: task.request,
        result: {...result, document: current.document, focusGeneration: generation,
          active: tab.active && window.focused && generation === focusGeneration}
      });
      if (!reply.ok) {
        await clearLease();
        return;
      }
    }
    if (lease === current && !reloading) timer = setTimeout(() => void poll(), 60);
  } catch {
    if (port && !reloading && lease === current) await clearLease();
  }
}

async function resume(saved) {
  const current = port;
  try {
    await requireSite(saved.origin);
    const ack = await chrome.tabs.sendMessage(saved.tab, {op: "identify"}, {documentId: saved.document});
    if (lease !== saved || port !== current) return;
    if (reloading || ack?.origin !== saved.origin || !(await exchange("resume", saved)).ok) {
      throw new Error();
    }
    if (lease === saved && port === current) void poll();
  } catch {
    if (lease === saved && port === current) await clearLease();
  }
}

async function pair(id, pairing) {
  if (connecting || lease) return {ok: false, code: "tab_lease_busy"};
  if (!epoch || !port || manual) return {ok: false, code: "tab_bridge_unavailable"};
  connecting = true;
  try {
    while (waiting && port) await new Promise(resolve => setTimeout(resolve, 10));
    if (!epoch || lease || manual) throw new Error();
    const tab = await chrome.tabs.get(id);
    if (!tab.active || !tab.url) throw new Error();
    const origin = new URL(tab.url).origin;
    if (!origin.startsWith("https://") &&
        (!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin) || origin.endsWith(":8001"))) throw new Error();
    await requireSite(origin);
    // Ask V2 to validate the code before injecting or reading the page DOM.
    const [frame] = await chrome.scripting.executeScript({
      target: {tabId: id}, func: () => null
    });
    const claim = {tab: id, origin, document: frame.documentId};
    const reply = await exchange("claim", {...claim, pairing});
    if (!reply.ok) {
      await clearLease();
      return {ok: false, code: "tab_pairing_denied"};
    }
    const saved = {...claim, lease: reply.lease};
    lease = saved;
    await chrome.scripting.executeScript({
      target: {tabId: id, documentIds: [frame.documentId]}, files: ["content_script.js"]
    });
    if (lease !== saved) throw new Error();
    void poll();
    return {ok: true};
  } catch {
    await clearLease();
    return {ok: false, code: "tab_pairing_denied"};
  } finally {
    connecting = false;
    scheduleIdlePoll();
  }
}

// A page may still be loading when the pipe's idle deadline expires.
async function keepAlive(current) {
  if (!reloading || lease !== current || !epoch) return;
  try {
    const reply = await exchange("poll");
    if (!reply.ok || reply.revoked) return clearLease();
    if (reloading && lease === current) timer = setTimeout(() => void keepAlive(current), 900);
  } catch {
    if (port && lease === current) await clearLease();
  }
}

async function documentUpdated(tab, change, info) {
  const current = lease;
  if (!current || tab !== current.tab) return;
  let origin;
  try { origin = new URL(change.url || info?.url || info?.pendingUrl || current.origin).origin; }
  catch { origin = ""; }
  if (origin !== current.origin) {
    await clearLease();
    return;
  }
  if (!(change.url || change.status === "loading" || change.status === "complete")) return;
  if (!reloading && change.status === "complete" && !change.url) return;
  const begin = !reloading;
  const generation = begin ? ++navigation : navigation;
  reloading = true;
  clearTimeout(timer);
  try {
    while (waiting && lease === current && generation === navigation) {
      await new Promise(resolve => setTimeout(resolve, 15));
    }
    if (lease !== current || generation !== navigation || !port) return;
    if (begin) {
      const reply = await exchange("document_lost", {tab, origin});
      if (!reply.ok) throw new Error();
    }
    if (change.status !== "complete" && !(change.url && info?.status === "complete")) {
      timer = setTimeout(() => void keepAlive(current), 900);
      return;
    }
    clearTimeout(timer);
    await requireSite(current.origin);
    const actual = await chrome.tabs.get(tab);
    if (new URL(actual.url).origin !== origin || actual.status !== "complete") throw new Error();
    const [frame] = await chrome.scripting.executeScript({
      target: {tabId: tab}, func: () => null
    });
    if (lease !== current || generation !== navigation) return;
    await chrome.scripting.executeScript({
      target: {tabId: tab, documentIds: [frame.documentId]}, files: ["content_script.js"]
    });
    if (lease !== current || generation !== navigation) return;
    const reply = await exchange("document_ready", {tab, origin, document: frame.documentId});
    if (!reply.ok) throw new Error();
    const fresh = {...current, document: frame.documentId};
    lease = fresh;
    reloading = false;
    void poll();
  } catch {
    if (lease === current) await clearLease();
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (sender.url !== chrome.runtime.getURL("pair.html")) return;
  if (message.type === "status") {
    sendResponse({connected: Boolean(port && epoch), reason: manual ? "manual" : reason, manual,
      lease: lease ? {tab: lease.tab, origin: lease.origin} : null});
    return;
  }
  if (message.type === "disconnect") {
    manual = true;
    clearTimeout(reconnectTimer);
    reconnectTimer = undefined;
    void clearLease().then(() => {
      if (port) disconnect(port);
      sendResponse({ok: true});
    });
    return true;
  }
  if (message.type === "reconnect") {
    manual = false;
    reconnectAttempts = 0;
    connect();
    sendResponse({ok: true});
    return;
  }
  if (message.type !== "pair") return;
  void pair(message.tab, message.pairing).then(sendResponse);
  return true;
});
chrome.permissions.onRemoved.addListener(() => { if (lease) void clearLease(); });
chrome.tabs.onRemoved.addListener(tab => { if (tab === lease?.tab) void clearLease(); });
chrome.tabs.onActivated.addListener(() => { focusGeneration++; });
chrome.windows.onFocusChanged.addListener(() => { focusGeneration++; });
chrome.tabs.onReplaced.addListener((_, old) => { if (old === lease?.tab) void clearLease(); });
// Loading and completion can arrive before the first native reply.
let updates = Promise.resolve();
chrome.tabs.onUpdated.addListener((tab, change, info) => {
  if (tab !== lease?.tab) return;
  const expected = lease.lease;
  updates = updates.then(() => {
    if (lease?.lease === expected) return documentUpdated(tab, change, info);
  }).catch(() => clearLease());
});
if (chrome.alarms) {
  chrome.alarms.create("bridge", {periodInMinutes: 0.5});
  chrome.alarms.onAlarm.addListener(alarm => {
    if (alarm.name === "bridge" && !port && !manual && !lease) connect();
  });
}
if (chrome.runtime.onStartup) chrome.runtime.onStartup.addListener(() => { if (!manual) connect(); });
if (chrome.runtime.onInstalled) chrome.runtime.onInstalled.addListener(details => {
  // A pre-0.2.1 install requested broad HTTPS and loopback permissions.
  // Clear those inherited grants on upgrade, not on unrelated browser updates.
  if (details.reason === "update" && details.previousVersion === "0.2.0") {
    void chrome.permissions.remove({origins: ["https://*/*", "http://127.0.0.1/*"]}).catch(() => {});
  }
  if (!manual) connect();
});
connect();
