/**
 * True when the browser says data is slow or saved (Data Saver, 2G, 3G): a
 * public page then shows its autoplay videos as posters with a Play button.
 * On a slow phone the home page's loops filled the line, and a tap on
 * "Try Postory" waited behind them for up to 42 s. Safari and Firefox do not
 * say, so they keep autoplay.
 */
export function onSlowConnection(): boolean {
  const connection = (navigator as Navigator & { connection?: { effectiveType?: string; saveData?: boolean } })
    .connection;
  if (!connection) return false;
  return connection.saveData === true || ["slow-2g", "2g", "3g"].includes(connection.effectiveType ?? "");
}
