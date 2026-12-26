"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { Cloud, KeyRound, Plug, X } from "lucide-react";
import { useIntl } from "react-intl";

import { BTN_CLAY, BTN_GHOST, BTN_SM, HOME_CARD, PILL, TILE_NEUTRAL } from "@/components/cards/cardStyles";
import { CommandCopy } from "@/components/localAi/CommandCopy";
import { OWN_AI_KEYS } from "@/edition/aiKeys";
import { useAuth } from "@/hooks/useAuth";
import { cn } from "@/lib/utils";
import { readCloudLink, type CloudLink } from "@/services/cloudLink";

/** Where a dismissal is kept: this browser alone, so the owner meets it again elsewhere until the AI works. */
const DISMISSED = "postory.ai-source.dismissed";

/** The owner's AI works here: the server's own OpenRouter key, the linked Postory Cloud account's, or a
 * subscription or Ollama server they turned on (`settings/general`). */
export function aiSourceReady(link: CloudLink, localSubscriptions: Partial<Record<string, boolean>> | undefined): boolean {
  return link.own_ai_key || (link.linked && link.use_ai) || Object.values(localSubscriptions ?? {}).some(Boolean);
}

/**
 * Home's first card on a server of one's own whose owner has no AI yet: the three ways to get one — the Postory
 * Cloud account (AI, approved network apps, sync), their own subscriptions or Ollama, or their own API key. A
 * newcomer otherwise met the cloud's start page and learned of it only from a failed chat turn.
 */
export function AiSourceCard() {
  const intl = useIntl();
  const { user } = useAuth();
  const [link, setLink] = useState<CloudLink | null>(null);
  // Read once on the client; the card draws nothing before the link is read, so the server's first render matches.
  const [dismissed, setDismissed] = useState(() => typeof window === "undefined" || window.localStorage.getItem(DISMISSED) === "1");

  // The link refuses an account not yet admitted (an unconfirmed email), so it is not asked then.
  const admitted = Boolean(user?.is_email_verified);
  useEffect(() => {
    if (!OWN_AI_KEYS || !admitted) return;
    let live = true;
    // A failed read shows nothing: the card is a pointer, never a gate.
    readCloudLink().then((read) => { if (live) setLink(read); }, () => {});
    return () => { live = false; };
  }, [admitted]);

  if (!OWN_AI_KEYS || !user || !link || dismissed) return null;
  // Only the owner chooses the AI of the whole server (`ai_choice`).
  if (!link.ai_choice || aiSourceReady(link, user.local_subscriptions)) return null;

  const t = (id: string, defaultMessage: string) => intl.formatMessage({ id, defaultMessage });
  const dismiss = () => {
    window.localStorage.setItem(DISMISSED, "1");
    setDismissed(true);
  };

  return (
    <section data-testid="ai-source-card" aria-labelledby="ai-source-title" className={cn(HOME_CARD, "relative w-full p-5 md:p-6")}>
      <button
        type="button"
        onClick={dismiss}
        aria-label={t("start.ai_source.dismiss", "Hide")}
        className="tap-target absolute right-3 top-3 grid size-8 place-items-center rounded-full text-muted-foreground hover:bg-panel hover:text-foreground"
      >
        <X className="size-4" aria-hidden />
      </button>
      <h2 id="ai-source-title" className="pr-10 text-lg font-medium tracking-[-0.02em] text-ink">
        {t("start.ai_source.title", "Choose how Postory runs its AI")}
      </h2>
      <p className="mt-1 text-sm text-muted-foreground">
        {t("start.ai_source.line", "This server has no AI yet. Pick one way; you can change it later in Settings.")}
      </p>
      <ul className="mt-5 grid gap-3 md:grid-cols-3">
        <Option
          testId="ai-source-cloud"
          icon={<Cloud aria-hidden />}
          title={t("start.ai_source.cloud.title", "Postory Cloud")}
          badge={t("start.ai_source.cloud.badge", "Easiest")}
          line={t("start.ai_source.cloud.line", "No keys or app reviews: AI on your plan’s credits, posting through its approved network apps, posts and media in sync.")}
        >
          <Link href="/settings/cloud" className={cn(BTN_CLAY, BTN_SM)} data-testid="ai-source-cloud-link">
            {t("start.ai_source.cloud.action", "Link Postory Cloud")}
          </Link>
        </Option>
        <Option
          testId="ai-source-subscription"
          icon={<Plug aria-hidden />}
          title={t("start.ai_source.subscription.title", "Your own subscription")}
          line={t("start.ai_source.subscription.line", "Claude, ChatGPT (Codex), Grok, Gemini (Antigravity), or the models on your own Ollama server.")}
        >
          <Link href="/settings/general#local-ai" className={cn(BTN_GHOST, BTN_SM)} data-testid="ai-source-subscription-link">
            {t("start.ai_source.subscription.action", "Set up")}
          </Link>
        </Option>
        <Option
          testId="ai-source-key"
          icon={<KeyRound aria-hidden />}
          title={t("start.ai_source.key.title", "Your own API key")}
          line={t("start.ai_source.key.line", "One OpenRouter key runs chat, posts, images and video. Put it in .env, then run:")}
        >
          <div className="w-full space-y-1.5 text-xs">
            <CommandCopy command="OPENROUTER_API_KEY=" />
            <CommandCopy command="docker compose up -d" />
          </div>
        </Option>
      </ul>
    </section>
  );
}

function Option({ testId, icon, title, badge, line, children }: {
  testId: string;
  icon: React.ReactNode;
  title: string;
  badge?: string;
  line: string;
  children: React.ReactNode;
}) {
  return (
    <li data-testid={testId} className="flex flex-col gap-2 rounded-xl border border-line2 bg-panel/60 p-4">
      <div className="flex items-center gap-2">
        <span className={TILE_NEUTRAL}>{icon}</span>
        <span className="text-[14px] font-medium text-foreground">{title}</span>
        {badge && <span className={cn(PILL, "bg-spot/[0.15] text-spot-text")}>{badge}</span>}
      </div>
      <p className="flex-1 text-[13px] leading-snug text-muted-foreground">{line}</p>
      <div className="flex flex-wrap items-center gap-2 pt-1">{children}</div>
    </li>
  );
}
