"use strict";

const demo = document.body.hasAttribute("data-demo");
if (demo) {
  document.querySelectorAll('form[method="post"] button').forEach(button => button.disabled = true);
}

const started = performance.now();
const serverTime = Number(document.body.dataset.now) || Date.now() / 1000;
const dials = document.querySelectorAll(".dial");

function renderTime() {
  const now = serverTime + (demo ? 0 : Math.floor((performance.now() - started) / 1000));
  for (const dial of dials) {
    const due = Number(dial.dataset.due);
    const start = Number(dial.dataset.start) || serverTime;
    const left = Math.max(0, due - now);
    const pad = n => String(n).padStart(2, "0");
    const mm = pad(Math.floor(left / 60) % 60);
    const ss = pad(left % 60);
    const prefix = left >= 3600 ? Math.floor(left / 3600) + ":" : "";
    dial.querySelector("strong").textContent = left ? prefix + mm + ":" + ss : "Due";
    dial.classList.toggle("due", !left);
    const fraction = Math.min(1, left / Math.max(1, due - start));
    dial.querySelector(".progress").setAttribute("stroke-dasharray", (fraction * 100) + " 100");
  }
}

if (dials.length) {
  renderTime();
  if (!demo) window.setInterval(renderTime, 1000);
}

for (const button of document.querySelectorAll("[data-confirm]")) {
  button.addEventListener("click", event => {
    if (!window.confirm(button.dataset.confirm)) event.preventDefault();
  });
}

const copy = document.getElementById("copy");
if (copy) {
  copy.hidden = false;
  copy.addEventListener("click", async () => {
    const source = document.getElementById("prompt");
    const status = document.getElementById("copy-status");
    try {
      await navigator.clipboard.writeText(source.value);
      status.textContent = "Copied";
    } catch {
      source.focus();
      source.select();
      status.textContent = "Copy the selected instructions manually.";
    }
  });
}

const schedule = document.getElementById("schedule");
if (schedule?.querySelector(".windows")) {
  const inputs = schedule.elements;
  const windows = schedule.querySelector(".windows");
  function validateSchedule() {
    let active = false;
    for (const suffix of ["", "2"]) {
      const start = inputs["fast_start" + suffix];
      const end = inputs["fast_end" + suffix];
      start.required = !!end.value;
      end.required = !!start.value;
      active ||= !!start.value || !!end.value;
      end.setCustomValidity(start.value && start.value === end.value
        ? "Choose an end time different from the start time." : "");
    }
    const fast = inputs.fast_interval_minutes;
    const normal = inputs.interval_minutes;
    if (!active && normal.valueAsNumber < fast.valueAsNumber && normal.valueAsNumber > 0) {
      fast.value = normal.value;
    }
    fast.setCustomValidity(fast.valueAsNumber > normal.valueAsNumber
      ? "The shorter interval must be no longer than the standard interval." : "");
  }
  schedule.addEventListener("input", validateSchedule);
  windows.addEventListener("invalid", () => windows.open = true, true);
  validateSchedule();
}
