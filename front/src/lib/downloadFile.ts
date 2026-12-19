/**
 * Save a stored file to the device under `name`. A plain `<a download>` is ignored for a file from another origin (our
 * storage): it only opens it, so its bytes are fetched first. Where the storage will not hand them to the page, the
 * file opens in a new tab to be saved from there.
 */
export async function downloadFile(url: string, name: string): Promise<void> {
  try {
    // Past the cache: a copy the <img> or player loaded carries no CORS headers and would refuse the fetch.
    const response = await fetch(url, { cache: "no-store" })
    if (!response.ok) throw new Error(`status ${response.status}`)
    const blob = await response.blob()
    const href = URL.createObjectURL(blob)
    const link = document.createElement("a")
    link.href = href
    link.download = withExtension(name, url)
    link.click()
    setTimeout(() => URL.revokeObjectURL(href), 1000)
  } catch {
    window.open(url, "_blank", "noopener")
  }
}

/** The name as it is when it ends as a file's does; else with the stored file's ending. */
function withExtension(name: string, url: string): string {
  const ending = /\.[a-z0-9]{2,5}$/i
  if (ending.test(name)) return name
  return name + (ending.exec(url.split(/[?#]/)[0])?.[0] ?? "")
}
