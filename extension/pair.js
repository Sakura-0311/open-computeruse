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
