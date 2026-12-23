// Keep the native POST and restore controls on back/forward cache navigation.
for (const form of document.querySelectorAll("form[data-invitation]")) {
  const button = form.querySelector("button[type=submit]");
  const label = button.textContent;
  form.addEventListener("submit", event => {
    if (button.disabled) {
      event.preventDefault();
      return;
    }
    form.setAttribute("aria-busy", "true");
    button.disabled = true;
    button.textContent = "Submitting…";
  });
  window.addEventListener("pageshow", () => {
    form.removeAttribute("aria-busy");
    button.disabled = false;
    button.textContent = label;
  });
}
