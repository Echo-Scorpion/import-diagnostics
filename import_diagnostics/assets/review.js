(() => {
  "use strict";
  const controls = document.querySelector(".controls");
  const buttons = Array.from(controls.querySelectorAll("button"));
  const search = controls.querySelector("input");
  const status = document.getElementById("matches");
  const panels = Array.from(document.querySelectorAll(".panel"));
  const initial = buttons.find(button => button.getAttribute("aria-pressed") === "true");
  const revealed = new Set();
  function refresh() {
    for (const details of revealed) details.open = false;
    revealed.clear();
    const panel = panels.find(section => !section.hidden);
    const query = search.value.trim().toLocaleLowerCase();
    const entries = Array.from(panel.querySelectorAll("[data-entry]"));
    let count = 0;
    for (const entry of entries) {
      entry.hidden = !entry.textContent.toLocaleLowerCase().includes(query);
      if (!entry.hidden) {
        count += 1;
        if (query) {
          for (const details of entry.querySelectorAll("details:not([open])")) {
            if (details.textContent.toLocaleLowerCase().includes(query)) {
              details.open = true;
              revealed.add(details);
            }
          }
        }
      }
    }
    status.textContent = query
      ? (count ? count + " of " + entries.length + " match" : "No matches. Clear the search to see all entries.")
      : "";
  }
  function select(button) {
    for (const other of buttons) other.setAttribute("aria-pressed", String(other === button));
    for (const panel of panels) panel.hidden = panel.id !== button.getAttribute("aria-controls");
    refresh();
  }
  for (const button of buttons) button.addEventListener("click", () => select(button));
  search.addEventListener("input", refresh);
  search.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      search.value = "";
      refresh();
    }
  });
  select(initial);
  controls.hidden = false;
  document.documentElement.classList.add("ready");
})();
