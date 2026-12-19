import { cn } from "@/lib/utils"

/** A chat document's format by its file name: the four the chat reads, else a plain "DOC". */
export type DocumentFormat = "pdf" | "docx" | "txt" | "md" | "doc"

export function documentFormat(name: string | null | undefined): DocumentFormat {
  const ext = (name ?? "").split(".").pop()?.toLowerCase() ?? ""
  if (ext === "pdf") return "pdf"
  if (ext === "docx" || ext === "doc") return "docx"
  if (ext === "md" || ext === "markdown") return "md"
  if (ext === "txt") return "txt"
  return "doc"
}

/** Each format's colour, as the apps that own it use it (Acrobat red, Word blue, Markdown violet, plain text grey). */
const COLOR: Record<DocumentFormat, string> = {
  pdf: "#E5484D",
  docx: "#2F6FEB",
  md: "#8E4EC6",
  txt: "#6F7A8A",
  doc: "#6F7A8A",
}

/**
 * A page with a folded corner, tinted in its format's colour, its format on a solid band ("PDF", "DOCX", "MD",
 * "TXT"). Sized by `className` (its box is 4:5); decorative — the name beside it says what it is.
 */
export function DocumentFormatIcon({ name, className }: { name: string | null | undefined; className?: string }) {
  const format = documentFormat(name)
  const color = COLOR[format]
  const label = format.toUpperCase()
  return (
    <svg
      viewBox="0 0 32 40"
      aria-hidden
      focusable="false"
      data-format={format}
      className={cn("shrink-0", className)}
    >
      <path d="M5 1h16l10 10v24a4 4 0 0 1-4 4H5a4 4 0 0 1-4-4V5a4 4 0 0 1 4-4Z" fill="#fff" />
      <path d="M5 1h16l10 10v24a4 4 0 0 1-4 4H5a4 4 0 0 1-4-4V5a4 4 0 0 1 4-4Z" fill={color} fillOpacity={0.08} stroke={color} strokeOpacity={0.45} strokeWidth={1.25} />
      <path d="M21 1v6a4 4 0 0 0 4 4h6" fill={color} fillOpacity={0.22} stroke={color} strokeOpacity={0.45} strokeWidth={1.25} strokeLinejoin="round" />
      <rect x="0" y="19" width={label.length > 3 ? 31 : 26} height="13" rx="3" fill={color} />
      <text
        x={label.length > 3 ? 15.5 : 13}
        y="28.6"
        textAnchor="middle"
        fill="#fff"
        fontSize={label.length > 3 ? 8 : 9}
        fontWeight={800}
        fontFamily="ui-sans-serif, system-ui, sans-serif"
        letterSpacing={0.2}
      >
        {label}
      </text>
    </svg>
  )
}
