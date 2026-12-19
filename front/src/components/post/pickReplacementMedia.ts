/**
 * Opens the native file picker to replace an expired media item. Calls
 * `onFiles` only when the user actually chose something. Shared by the post
 * cards' media galleries.
 */
export function pickReplacementMedia(onFiles: (files: File[]) => void) {
  const input = document.createElement("input")
  input.type = "file"
  input.accept = "image/jpeg,image/png,image/webp,image/gif,video/mp4,video/quicktime"
  input.multiple = true
  input.onchange = (e) => {
    const files = (e.target as HTMLInputElement).files
    if (!files || files.length === 0) return
    onFiles(Array.from(files))
  }
  // In the page for its click: view mode answers it with the plans (BillingLimitProvider).
  input.hidden = true
  document.body.append(input)
  input.click()
  input.remove()
}
