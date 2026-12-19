"use client";

import { MessageSquare } from "lucide-react";
import { useIntl } from "react-intl";

import { useFirstAsks } from "./useFirstAsks";

/**
 * "What do I ask first?" for someone whose AI app is connected but has never
 * asked anything — where a letter about it lands them,
 * and /welcome step 2 the moment the app is linked (its own `title`); the
 * consent page shows one of the same asks before Allow. Jobs worth doing, not
 * a connection test, fitted to the connected channels (`firstAsks.ts`). The
 * public guide's `FIRST_PROMPTS` (`app/features/mcp/content.ts`) and the
 * server's prompts `reply_inbox`, `plan_week` (`back/app/mcp/prompts.py`)
 * say the same two general jobs: change them together.
 * (The empty state's "Once connected, try asking" copy was removed by the.)
 */
export function McpFirstAsks({ title: ownTitle }: { title?: string }) {
  const intl = useIntl();
  const asks = useFirstAsks();
  const title = ownTitle ?? intl.formatMessage({
    id: "mcp.manage.try_ask_title_connected",
    defaultMessage: "Your AI agent is connected. Try asking",
  });
  return (
    <section
      aria-labelledby="mcp-first-asks"
      // The Card rhythm of the cards beside it on /ai-apps (24px, CardTitle size).
      className="w-full rounded-2xl border border-border bg-card p-6 text-left"
    >
      <h3
        id="mcp-first-asks"
        className="text-base font-semibold text-foreground"
      >
        {title}
      </h3>
      <ul className="mt-3 space-y-2">
        {asks?.map((ask) => (
          <li key={ask.id} className="flex gap-2.5 text-sm leading-relaxed text-foreground-secondary">
            <MessageSquare className="mt-[3px] size-4 shrink-0 text-spot-text" aria-hidden="true" />
            <span className="min-w-0 break-words">{ask.text}</span>
          </li>
        ))}
      </ul>
      <p className="mt-3 text-xs leading-relaxed text-muted-foreground">
        {intl.formatMessage({
          id: "mcp.manage.try_ask_claude_note",
          defaultMessage:
            "In Claude, Postory also has ready-made prompts: open the “+” menu in the chat box.",
        })}
      </p>
    </section>
  );
}
