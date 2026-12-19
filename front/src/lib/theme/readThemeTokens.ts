/**
 * Theme tokens as the browser resolves them from app/globals.css, for code that
 * must hand a colour to something that cannot read our CSS (a payment provider's card iframe).
 *
 * Read off a hidden probe carrying the scheme's class (`.light` / `.dark`, the
 * two token blocks), so the answer is the scheme asked for even while
 * next-themes has not yet flipped <html> — its class lands in an effect after
 * the render that already sees the new `resolvedTheme`.
 */
export function readThemeTokens<K extends string>(
  dark: boolean,
  names: readonly K[],
): Record<K, string> {
  const out = {} as Record<K, string>;
  if (typeof document === "undefined") {
    for (const name of names) out[name] = "";
    return out;
  }
  const probe = document.createElement("div");
  probe.className = dark ? "dark" : "light";
  probe.hidden = true;
  document.body.appendChild(probe);
  try {
    const style = getComputedStyle(probe);
    for (const name of names) out[name] = style.getPropertyValue(`--${name}`).trim();
  } finally {
    probe.remove();
  }
  return out;
}
