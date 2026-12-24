const output = document.querySelector("output");
const status = document.querySelector("#status");
const fieldset = document.querySelector("fieldset");
const input = document.querySelector("input");
const t = key => chrome.i18n.getMessage(key);
document.documentElement.lang = chrome.i18n.getUILanguage();
document.querySelector("h1").textContent = t("title");
document.querySelector("summary").textContent = t("pairing");
document.querySelector("label").firstChild.textContent = t("code") + " ";
document.querySelector("form button").textContent = t("pair");
for (const key of ["disconnect", "reconnect"]) document.getElementById(key).textContent = t(key);

const allowSite = document.querySelector("#allowSite");
const siteStatus = document.querySelector("#siteStatus");
let site;
allowSite.textContent = t("allowSite");
async function refreshSite() {
  site = undefined;
  allowSite.disabled = true;
  try {
    const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
    const u = new URL(tab.url);
    if (!(u.protocol === "https:" || (u.protocol === "http:" && u.hostname === "127.0.0.1" && u.port && u.port !== "8001"))) {
      siteStatus.textContent = t("siteUnavailable");
      return;
    }
    const pattern = u.protocol + "//" + u.hostname + "/*";
    const granted = (await chrome.permissions.getAll()).origins?.includes(pattern);
    site = {pattern, origin: u.origin};
    siteStatus.textContent = (granted ? t("siteGranted") : t("siteRequired")) + " " + u.origin;
    allowSite.disabled = granted;
  } catch {
    siteStatus.textContent = t("siteUnavailable");
  }
}
allowSite.addEventListener("click", () => {
  const selected = site;
  if (!selected || allowSite.disabled) return;
  // Invoke directly in the user click handler, never from a native request
  // or a background worker. Chrome match patterns have host, not port, scope;
  // V2 independently requires the exact origin (including port).
  allowSite.disabled = true;
  chrome.permissions.request({origins: [selected.pattern]}).catch(() => false).finally(refreshSite);
});
void refreshSite();

async function refresh() {
  try {
    const state = await chrome.runtime.sendMessage({type: "status"});
    const reasons = {manual: t("manual"), host: t("register"), starting: t("starting"), service: t("service")};
    fieldset.disabled = !state.connected || Boolean(state.lease);
    if (fieldset.disabled) input.value = "";
    status.textContent = state.connected
      ? t("connected") + " · " + (state.lease ? t("paired") + " " + state.lease.origin : t("none"))
      : t("offline") + " · " + (reasons[state.reason] || t("service"));
  } catch {
    fieldset.disabled = true;
    input.value = "";
    status.textContent = t("offline") + " · " + t("service");
  }
}

document.querySelector("#disconnect").addEventListener("click", async () => {
  await chrome.runtime.sendMessage({type: "disconnect"});
  await refresh();
});

document.querySelector("#reconnect").addEventListener("click", async () => {
  await chrome.runtime.sendMessage({type: "reconnect"});
  setTimeout(refresh, 300);
});

document.querySelector("form").addEventListener("submit", async event => {
  event.preventDefault();
  if (fieldset.disabled) return;
  try {
    const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
    const pairing = document.querySelector("input").value.trim();
    document.querySelector("input").value = "";
    const result = await chrome.runtime.sendMessage({type: "pair", tab: tab.id, pairing});
    output.textContent = result.ok ? t("paired") : t("denied");
    await refresh();
  } catch {
    output.textContent = t("denied");
  }
});

void refresh();
setInterval(refresh, 1000);
