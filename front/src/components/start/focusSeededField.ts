/**
 * Focus a composer field the page just filled, caret at the end (or on `select`),
 * once it is there — and again each time it is swapped for a new one (a skeleton
 * becoming the field, the page mounting once the user is known) — until the user
 * acts (a key or a pointer anywhere) or the focus goes somewhere else. Nothing is
 * timed but the end of a watch for a field that never comes. Returns its stop.
 */
export function focusSeededField(
  findField: () => HTMLTextAreaElement | null | undefined,
  select: [number, number] | null = null,
  maxWatchMs = 15_000,
): () => void {
  let focused: HTMLTextAreaElement | null = null;
  let stopped = false;
  const focusField = () => {
    if (stopped) return;
    const field = findField();
    if (!field || !field.isConnected) return;
    const active = document.activeElement;
    if (active === field) return;
    // The user (or the page) put the focus somewhere else: leave it there.
    if (focused && active && active !== document.body && active !== focused) {
      stop();
      return;
    }
    field.focus();
    const [from, to] = !focused && select ? select : [field.value.length, field.value.length];
    field.setSelectionRange(from, to);
    focused = field;
  };
  const observer = new MutationObserver(focusField);
  const frame = window.requestAnimationFrame(focusField);
  const giveUp = window.setTimeout(() => stop(), maxWatchMs);
  function stop() {
    if (stopped) return;
    stopped = true;
    observer.disconnect();
    window.cancelAnimationFrame(frame);
    window.clearTimeout(giveUp);
    window.removeEventListener("pointerdown", stop, true);
    window.removeEventListener("keydown", stop, true);
  }
  observer.observe(document.body, { childList: true, subtree: true });
  window.addEventListener("pointerdown", stop, true);
  window.addEventListener("keydown", stop, true);
  return stop;
}
