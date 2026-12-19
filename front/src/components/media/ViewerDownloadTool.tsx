"use client"

import { Download, Loader2 } from "lucide-react"
import { useState } from "react"
import { useIntl } from "react-intl"

import { downloadFile } from "@/lib/downloadFile"

import { ViewerTool } from "./MediaViewer"

/** Download in the viewer's header: the file saved to the device under its name. */
export function ViewerDownloadTool({ url, name, testId }: { url: string; name: string; testId: string }) {
  const intl = useIntl()
  const [saving, setSaving] = useState<string | null>(null)
  const busy = saving === url
  return (
    <ViewerTool label={intl.formatMessage({ id: "media_library.download", defaultMessage: "Download" })} testId={testId} disabled={busy}
      onClick={() => { setSaving(url); void downloadFile(url, name).finally(() => setSaving(null)) }}>
      {busy ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <Download className="size-4" aria-hidden />}
    </ViewerTool>
  )
}
