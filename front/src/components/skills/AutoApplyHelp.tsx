"use client";

import { Info } from "lucide-react";
import { useIntl } from "react-intl";

import { Hint } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

/** The "Use automatically" switch's help: an info icon whose hint says how the switch works. */
export function AutoApplyHelp({ className }: { className?: string }) {
  const intl = useIntl();
  const text = intl.formatMessage({
    id: "skills.auto.help",
    defaultMessage: "On: Postory uses this skill by itself when a request fits its “When to use”. Off: only when you call it with /name.",
  });
  return (
    <Hint content={text} tapToOpen>
      <button
        type="button"
        aria-label={text}
        onClick={(event) => event.stopPropagation()}
        className={cn("tap-target relative inline-flex size-4 shrink-0 items-center justify-center rounded-full text-faint outline-none hover:text-ink focus-visible:ring-2 focus-visible:ring-ring", className)}
        data-testid="skill-auto-help"
      >
        <Info className="size-3.5" aria-hidden />
      </button>
    </Hint>
  );
}
