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
