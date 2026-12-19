/**
 * Clipboard write that survives browsers without the async API (X's and
 * Facebook's in-app browsers on Android are real traffic for public tools):
 * a hidden textarea and `execCommand("copy")`. Throws when both fail.
 */
export async function copyText(text: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text)
      return
    } catch {
      // Permission refused or not focused: try the old way below.
    }
  }
  const ta = document.createElement("textarea")
  ta.value = text
  ta.setAttribute("readonly", "")
  ta.style.position = "fixed"
  ta.style.top = "0"
  ta.style.opacity = "0"
  document.body.appendChild(ta)
  ta.select()
  ta.setSelectionRange(0, text.length)
  try {
    if (!document.execCommand("copy")) throw new Error("execCommand copy failed")
  } finally {
    document.body.removeChild(ta)
  }
}
