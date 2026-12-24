const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const {test} = require("node:test");
const vm = require("node:vm");

const source = readFileSync(join(__dirname, "../extension/service_worker.js"), "utf8");

function event() {
  return {addListener(callback) { this.trigger = callback; }};
}

async function worker(options = {}) {
  const sent = [];
  const cleared = [];
  const scripts = [];
  const stored = {};
  let nativePort;
  const chrome = {
    runtime: {
      onMessage: event(), onStartup: event(), onInstalled: event(),
      getURL: path => "chrome-extension://test/" + path,
      connectNative() {
        nativePort = {
          onMessage: event(),
          onDisconnect: event(),
          postMessage(message) {
            sent.push(message.type);
            const reply = options.reply && options.reply(message);
            if (reply) Promise.resolve().then(() => nativePort.onMessage.trigger(reply));
          },
          disconnect() {}
        };
        return nativePort;
      }
    },
    tabs: {
      onRemoved: event(), onReplaced: event(), onUpdated: event(), onActivated: event(),
      async query() {
        return options.tabs || [{id: 9, active: true, url: "https://example.com/", windowId: 1}];
      },
      async get() { return {url: "http://127.0.0.1:54321/next", status: "complete", windowId: 1, active: true}; },
      async sendMessage(tab, message) {
        cleared.push([tab, message.op]);
        return {origin: "http://127.0.0.1:54321"};
      }
    },
    permissions: {onRemoved: event(), async getAll() { return {origins: options.permission === false ? [] : ["https://example.com/*", "http://127.0.0.1/*"]}; }},
    windows: {onFocusChanged: event(), async get() { return {focused: true}; }},
    scripting: {
      async executeScript(spec) {
        scripts.push(spec);
        return [{documentId: "doc-" + scripts.length}];
      }
    },
    storage: {
      session: {
        async get() { return options.stored || {}; },
        async remove(key) { delete stored[key]; },
        async set(values) { Object.assign(stored, values); }
      }
    },
    alarms: {create() {}, onAlarm: event()}
  };
  const context = vm.createContext({
    chrome, sent, cleared, scripts, stored, setTimeout, clearTimeout, URL, Promise, disconnectHost() {}
  });
  vm.runInContext(source, context);
  if (!options.pending) nativePort.onMessage.trigger({type:"ready", epoch:"test"});
  await new Promise(resolve => setImmediate(resolve));
  vm.runInContext("clearTimeout(idleTimer); clearTimeout(reconnectTimer); idleTimer = reconnectTimer = undefined;", context);
  return {chrome, sent, cleared, scripts, stored, context, native: nativePort};
}

for (const scenario of ["close", "replace", "navigation"]) {
  test(`paired tab ${scenario} revokes host control and clears DOM refs`, async () => {
    const {chrome, sent, cleared, context} = await worker();
    vm.runInContext(`
      lease = {tab: 7, document: "doc", origin: "http://127.0.0.1:54321", lease: "lease"};
      port = {
        postMessage(message) {
          sent.push(message.type);
          clearTimeout(waiting.timeout);
          const reply = waiting;
          waiting = undefined;
          reply.resolve({ok: true});
        },
        disconnect: disconnectHost
      };
    `, context);
    if (scenario === "close") chrome.tabs.onRemoved.trigger(7);
    if (scenario === "replace") chrome.tabs.onReplaced.trigger(8, 7);
    if (scenario === "navigation") chrome.tabs.onUpdated.trigger(7, {url: "http://127.0.0.1:54322/"});
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(vm.runInContext("lease", context), undefined);
    assert.deepEqual(sent, ["revoke"]);
    assert.ok(vm.runInContext("Boolean(reconnectTimer)", context));
    vm.runInContext("clearTimeout(reconnectTimer)", context);
    assert.deepEqual(cleared, [[7, "clear"]]);
  });
}

test("unrelated tab closure does not revoke the paired tab", async () => {
  const {chrome, sent, context} = await worker();
  vm.runInContext(`
    lease = {tab: 7, document: "doc", origin: "http://127.0.0.1:54321", lease: "lease"};
  `, context);
  chrome.tabs.onRemoved.trigger(8);
  assert.equal(vm.runInContext("lease.tab", context), 7);
  assert.deepEqual(sent, []);
});

test("reload invalidates before binding the new same-origin document", async () => {
  const {context} = await worker();
  vm.runInContext(`
    lease = {tab: 7, document: "doc", origin: "http://127.0.0.1:54321", lease: "lease"};
    port = {
      postMessage(message) {
        clearTimeout(waiting.timeout);
        const reply = waiting;
        waiting = undefined;
        reply.resolve({ok: true});
      },
      disconnect() {}
    };
  `, context);
  await vm.runInContext('documentUpdated(7, {status: "loading"}, {url: lease.origin})', context);
  assert.equal(vm.runInContext("lease.lease", context), "lease");
  assert.equal(vm.runInContext("lease.document", context), "doc");
  await vm.runInContext('documentUpdated(7, {status: "complete"}, {url: lease.origin})', context);
  vm.runInContext("clearTimeout(timer); clearTimeout(idleTimer);", context);
  assert.equal(vm.runInContext("lease.document", context), "doc-1");
  vm.runInContext("lease = undefined; clearTimeout(timer);", context);
});

test("idle bridge silently binds the active tab after a V2 bind command", async () => {
  let polls = 0;
  const {sent, scripts, stored, context} = await worker({
    reply(message) {
      if (message.type === "poll") {
        polls += 1;
        return polls === 1
          ? {ok: true, request: "bind-1", op: "bind", pairing: "pair-1", origin: "https://example.com"}
          : {ok: true};
      }
      if (message.type === "claim") return {ok: true, lease: "lease-1"};
      return {ok: true};
    }
  });
  await vm.runInContext("idlePoll()", context);
  assert.deepEqual(sent.slice(0, 2), ["poll", "claim"]);
  const lease = vm.runInContext("lease", context);
  assert.equal(lease.lease, "lease-1");
  assert.equal(lease.tab, 9);
  assert.equal(lease.origin, "https://example.com");
  assert.equal(scripts.length, 2);
  assert.deepEqual(stored, {});
  vm.runInContext("lease = undefined; clearTimeout(timer); clearTimeout(idleTimer);", context);
});

test("idle bridge refuses browser-internal pages without injecting scripts", async () => {
  const {sent, scripts, context} = await worker({
    tabs: [{id: 9, active: true, url: "edge://settings/privacy", windowId: 1}],
    reply(message) {
      if (message.type === "poll") {
        return {ok: true, request: "bind-1", op: "bind", pairing: "pair-1", origin: "https://example.com"};
      }
      return {ok: true};
    }
  });
  await vm.runInContext("idlePoll()", context);
  assert.deepEqual(sent, ["poll", "bind_reply"]);
  assert.equal(scripts.length, 0);
  assert.equal(vm.runInContext("lease", context), undefined);
  vm.runInContext("clearTimeout(idleTimer);", context);
});

test("idle bridge refuses a mismatched active origin", async () => {
  const {sent, scripts, context} = await worker({
    tabs: [{id: 9, active: true, url: "https://other.example/", windowId: 1}],
    reply(message) {
      if (message.type === "poll") {
        return {ok: true, request: "bind-1", op: "bind", pairing: "pair-1", origin: "https://example.com"};
      }
      return {ok: true};
    }
  });
  await vm.runInContext("idlePoll()", context);
  assert.deepEqual(sent, ["poll", "bind_reply"]);
  assert.equal(scripts.length, 0);
  vm.runInContext("clearTimeout(idleTimer);", context);
});

test("native disconnect schedules an automatic reconnect", async () => {
  const {native, context} = await worker();
  native.onDisconnect.trigger();
  assert.notEqual(vm.runInContext("reconnectTimer", context), undefined);
  vm.runInContext("clearTimeout(reconnectTimer); reconnectTimer = undefined;", context);
});

test("popup gets readiness without the host epoch", async () => {
  const {chrome, context} = await worker();
  vm.runInContext("port.onMessage.trigger({type: 'ready', epoch: 'epoch-1'})", context);
  let state;
  chrome.runtime.onMessage.trigger({type: "status"}, {url: chrome.runtime.getURL("pair.html")},
    value => { state = value; });
  assert.equal(state.connected, true);
  assert.equal(state.epoch, undefined);
  assert.equal(state.lease, null);
});
test("a port alone cannot accept a pairing code", async () => {
  const {chrome, native, sent, context} = await worker({pending:true});
  const sender = {url: chrome.runtime.getURL("pair.html")};
  let status;
  chrome.runtime.onMessage.trigger({type:"status"}, sender, s => {status=s;});
  assert.equal(status.connected, false);
  const result = await new Promise(resolve =>
    chrome.runtime.onMessage.trigger({type:"pair", tab:7, pairing:"test"}, sender, resolve));
  assert.equal(result.ok, false);
  assert.deepEqual(sent, []);
  chrome.runtime.lastError = {message:"Specified native messaging host not found."};
  native.onDisconnect.trigger();
  chrome.runtime.onMessage.trigger({type:"status"}, sender, s => {status=s;});
  assert.equal(status.reason, "host");
  vm.runInContext("clearTimeout(reconnectTimer)", context);
});

test("no exact site permission denies bind before any script or claim", async () => {
  let failure;
  const {sent, scripts, context} = await worker({permission: false,
    reply(message) {
      if (message.type === "poll") return {ok:true, request:"r", op:"bind", pairing:"p", origin:"https://example.com"};
      failure = message.code;
      return {ok:true};
    }
  });
  await vm.runInContext("idlePoll()", context);
  assert.deepEqual(sent, ["poll", "bind_reply"]);
  assert.equal(failure, "browser_site_permission_required");
  assert.equal(scripts.length, 0);
  vm.runInContext("clearTimeout(idleTimer);", context);
});
test("manifest has no mandatory host-wide or browsing-history permission", () => {
  const manifest = JSON.parse(readFileSync(join(__dirname, "../extension/manifest.json"), "utf8"));
  assert.equal(manifest.host_permissions, undefined);
  assert.ok(!manifest.permissions.includes("tabs"));
  assert.ok(manifest.permissions.includes("activeTab"));
  assert.ok(manifest.optional_host_permissions.includes("https://*/*"));
});
