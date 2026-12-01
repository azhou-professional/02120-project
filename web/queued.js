// A switch whose change is queued while a Monte Carlo run is going.
//
// A run copies its settings once, when it starts (mc.js, startRun), so flipping a switch mid-run can
// never change that run. Applying the change straight away would still make the rest of the page
// disagree with the run (for example the live view, which is replaying the run's trials). So while a
// run is going the switch can still be flipped, but `apply` waits until the run ends.
//
//   id       the switch's id. The page also has `${id}-lock` (a lock icon) and `${id}-queued` (the warning line).
//   apply    makes the switch's current value take effect (the same function the switch calls normally)
//   runUses  turns a true/false value into words, for "The current run still uses <words>."
//
// lock() is called when a run starts, unlock() when it ends (finished or cancelled).
export function queuedSwitch(id, { apply, runUses }) {
  const input = document.getElementById(id);
  const lockIcon = document.getElementById(`${id}-lock`);
  const warning = document.getElementById(`${id}-queued`);
  let runValue = null;                       // the value the current run uses; null when no run is going

  const pending = () => runValue !== null && input.checked !== runValue;
  function showWarning() {                   // empty text hides the line (CSS: .queued:empty)
    warning.textContent = pending()
      ? `⚠ Queued: takes effect when this run ends. The current run still uses ${runUses(runValue)}.`
      : "";
  }

  input.addEventListener("change", () => { if (runValue === null) apply(); else showWarning(); });

  return {
    // The lock icon is an <svg>, which has no .hidden property (only HTML elements do), so set the attribute.
    lock() { runValue = input.checked; lockIcon.toggleAttribute("hidden", false); showWarning(); },
    unlock() {
      const changed = pending();
      runValue = null;
      lockIcon.toggleAttribute("hidden", true);
      showWarning();
      if (changed) apply();                  // the queued change takes effect now
    },
    pending,
  };
}
