// Settings whose changes are queued while a Monte Carlo run is going.
//
// A run copies its settings once, when it starts (mc.js, startRun), so changing an input mid-run can never
// change that run. Applying the change straight away would still make the rest of the page disagree with
// the run (for example the live view, which is replaying the run's trials). So during a run the inputs stay
// usable, but the caller holds back its "apply" until the run ends, and a warning line says what is queued.
//
// One queued setting is a group of inputs that share one warning line:
//   ids       the inputs (their value is .checked for switches, .value for everything else)
//   warnId    the warning line, an empty <div class="queued" role="status"> (empty = hidden by CSS)
//   describe  optional {id: (value, run) => words}: how to say what the run still uses, e.g. "PDOP ≤ 6".
//             `run` holds all the group's values at the start of the run, by id. Repeated words are said once.
//   note      optional sentence added to the warning
//
// The caller wires it up like this:
//   input listener:  if (q.running) q.update(); else apply();
//   run starts:      q.lock();
//   run ends:        if (q.unlock()) apply();      // unlock() returns true if something was queued
//   q.value(id)      the value in effect: the run's value during a run, the input's value otherwise
const LOCK_TITLE = "This run keeps its setting. A change here applies when the run ends.";

// A small padlock (inline SVG). `hidden` is an attribute on SVG elements: they have no .hidden property.
export function lockIcon(title = LOCK_TITLE) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", "q-lock");
  svg.setAttribute("viewBox", "0 0 12 14");
  svg.setAttribute("width", "11");
  svg.setAttribute("height", "13");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", title);
  svg.innerHTML = `<title>${title}</title><rect x="1" y="6" width="10" height="8" fill="currentColor"/>` +
                  `<path d="M3.2 6V4.2a2.8 2.8 0 0 1 5.6 0V6" fill="none" stroke="currentColor" stroke-width="1.6"/>`;
  return svg;
}

export function queuedSetting({ ids, warnId, describe = {}, note = "" }) {
  const inputs = ids.map((id) => document.getElementById(id));
  const warning = document.getElementById(warnId);
  const valueOf = (el) => (el.type === "checkbox" ? el.checked : el.value);

  // One padlock after each input (after the whole label for a switch), shown only during a run.
  const icons = inputs.map((el) => {
    const icon = lockIcon();
    icon.setAttribute("hidden", "");
    (el.closest("label.chk") || el).after(icon);
    return icon;
  });

  let snapshot = null;                       // the values the current run uses; null when no run is going
  const changedIds = () => (snapshot === null ? [] : ids.filter((id, k) => valueOf(inputs[k]) !== snapshot[k]));

  function update() {                        // refresh the warning line
    const changed = changedIds();
    if (changed.length === 0) { warning.textContent = ""; return; }
    const run = Object.fromEntries(ids.map((id, k) => [id, snapshot[k]]));
    const was = [...new Set(changed.filter((id) => describe[id]).map((id) => describe[id](run[id], run)))];
    warning.textContent = "⚠ Queued: takes effect when this run ends." +
      (was.length ? ` The current run still uses ${was.join(", ")}.` : "") + (note ? ` ${note}` : "");
  }

  return {
    get running() { return snapshot !== null; },
    lock() {
      snapshot = inputs.map(valueOf);
      icons.forEach((icon) => icon.removeAttribute("hidden"));
      update();
    },
    unlock() {
      const queued = changedIds().length > 0;
      snapshot = null;
      icons.forEach((icon) => icon.setAttribute("hidden", ""));
      update();
      return queued;
    },
    update,
    value: (id) => (snapshot === null ? valueOf(inputs[ids.indexOf(id)]) : snapshot[ids.indexOf(id)]),
  };
}
