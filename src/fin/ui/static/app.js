const SENDING = "data-sending";

function buttonsOf(source) {
  if (source.matches("button, input[type=submit]")) return [source];
  return [...source.querySelectorAll("button, input[type=submit]")];
}

document.addEventListener("htmx:beforeRequest", (event) => {
  const source = event.detail.elt;
  if (event.detail.requestConfig.verb !== "post" || !(source instanceof Element)) return;
  for (const button of buttonsOf(source)) {
    if (button.disabled) continue;
    button.disabled = true;
    button.setAttribute(SENDING, "");
  }
});

document.addEventListener("htmx:afterRequest", (event) => {
  const source = event.detail.elt;
  if (!(source instanceof Element)) return;
  for (const button of buttonsOf(source)) {
    if (!button.hasAttribute(SENDING)) continue;
    button.disabled = false;
    button.removeAttribute(SENDING);
  }
});

const CHAT = "fin-chat";

function showChat(open) {
  const frame = document.getElementById("frame");
  if (!frame) return;
  frame.dataset.chat = open ? "open" : "closed";
  localStorage.setItem(CHAT, frame.dataset.chat);
}

function restoreChat() {
  showChat(localStorage.getItem(CHAT) === "open");
}

document.addEventListener("DOMContentLoaded", restoreChat);
document.addEventListener("htmx:afterSettle", (event) => {
  if (event.detail.elt === document.body) restoreChat();
});

const TAB = "fin-tab:";

function selectTab(tab) {
  for (const other of tab.closest("[role=tablist]").querySelectorAll("[role=tab]")) {
    const on = other === tab;
    other.setAttribute("aria-selected", on ? "true" : "false");
    other.tabIndex = on ? 0 : -1;
    const panel = document.getElementById(other.getAttribute("aria-controls"));
    if (panel) panel.hidden = !on;
  }
}

function restoreTabs(first) {
  const target = location.hash ? document.getElementById(location.hash.slice(1)) : null;
  const panel = target?.closest("[role=tabpanel]");
  const id = panel ? panel.getAttribute("aria-labelledby") : sessionStorage.getItem(TAB + location.pathname);
  const tab = id ? document.getElementById(id) : null;
  if (!tab?.matches("[role=tab]")) return;
  selectTab(tab);
  if (panel && first) target.scrollIntoView({ block: "nearest" });
}

document.addEventListener("DOMContentLoaded", () => {
  restoreTabs(true);
  const here = document.querySelector(".sidebar [aria-current=page]");
  if (here) here.scrollIntoView({ block: "nearest" });
});
document.addEventListener("htmx:afterSwap", () => restoreTabs(false));

function keepTab(event) {
  const list = event.target instanceof Element ? event.target.closest("[role=tablist]") : null;
  const tab = list?.querySelector("[role=tab][aria-selected=true]");
  if (!tab) return;
  sessionStorage.setItem(TAB + location.pathname, tab.id);
  if (location.hash) history.replaceState(null, "", location.pathname + location.search);
}

document.addEventListener("click", keepTab);
document.addEventListener("keydown", keepTab);

document.addEventListener("click", (event) => {
  if (!(event.target instanceof Element) || !event.target.closest("[data-chat-close]")) return;
  showChat(false);
  document.querySelector("[data-chat-open]")?.focus();
});

let asked = false;

document.addEventListener("htmx:beforeRequest", (event) => {
  const target = event.detail.target;
  const source = event.detail.elt;
  if (target?.id === "chat" && source instanceof Element && !source.closest("#chat")) {
    showChat(true);
    asked = true;
  }
});

document.addEventListener("htmx:afterSettle", () => {
  const box = document.getElementById("chat-text");
  if (!asked || !box) return;
  asked = false;
  box.focus();
  box.setSelectionRange(box.value.length, box.value.length);
});
