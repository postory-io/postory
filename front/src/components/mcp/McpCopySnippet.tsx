"use client";

import { useEffect, useState } from "react";
import { useIntl } from "react-intl";
import { Check, Copy } from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

/**
 * A labelled command or config with a Copy button, for the AI apps tabs
 * (Connect, API keys). The clipboard is guarded as in `features/mcp/CopyBlocks`:
 * undefined on an insecure origin, rejected without permission — the text
 * still selects by hand. A long line wraps on screen (B5b qa: a scrolled line
 * read as cut off at 390px and in narrow cards, with no visible scrollbar);
 * the wrap is soft, so Copy and a hand selection still paste one line.
 */
export function McpCopySnippet({
  label,
  body,
  testId,
  onCopied,
  copyOnClick = false,
}: {
  label: string;
  body: string;
  testId?: string;
  /** After a copy that landed in the clipboard — /welcome's analytics seam. */
  onCopied?: () => void;
  /** A click on the text copies too (`AiAppSetup`: people click the URL, not Copy); a hand selection still selects. */
  copyOnClick?: boolean;
}) {
  const intl = useIntl();
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(timer);
  }, [copied]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(body);
      setCopied(true);
      onCopied?.();
    } catch {
      // Selecting the text still works.
    }
  };

  const copyHint = intl.formatMessage({ id: "mcp.snippet.click_to_copy", defaultMessage: "Click to copy" });
  // A click that ends a text selection is the user selecting by hand, not copying.
  const copyFromText = () => {
    if (window.getSelection()?.toString()) return;
    void copy();
  };

  return (
    <div className="min-w-0 rounded-xl border border-border" data-testid={testId}>
      <div className="flex items-center justify-between gap-2 border-b border-border bg-muted/50 px-3 py-1.5">
        <span className="min-w-0 truncate text-xs text-muted-foreground">{label}</span>
        <Button
          variant="ghost"
          size="sm"
          className="h-7 shrink-0 px-2"
          onClick={copy}
          aria-label={intl.formatMessage({ id: "mcp.snippet.copy_label", defaultMessage: "Copy {what}" }, { what: label })}
        >
          {copied ? (
            <>
              <Check className="mr-1 size-3.5 text-spot-text" aria-hidden="true" />
              {intl.formatMessage({ id: "mcp.manage.copied", defaultMessage: "Copied" })}
            </>
          ) : (
            <>
              <Copy className="mr-1 size-3.5" aria-hidden="true" />
              {intl.formatMessage({ id: "mcp.manage.copy", defaultMessage: "Copy" })}
            </>
          )}
        </Button>
      </div>
      <pre
        className={cn(
          "whitespace-pre-wrap px-3 py-2 font-mono text-[12.5px] leading-relaxed text-foreground [overflow-wrap:anywhere]",
          copyOnClick && "cursor-pointer rounded-b-xl hover:bg-muted/30",
        )}
        {...(copyOnClick ? { onClick: copyFromText, title: copyHint } : {})}
      >
        <code>{body}</code>
      </pre>
    </div>
  );
}
