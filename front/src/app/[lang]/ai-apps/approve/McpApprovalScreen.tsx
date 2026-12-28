"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "@/components/i18n/SiteLink";
import { useSearchParams } from "next/navigation";
import analytics from "@/lib/analytics";
import { useIntl } from "react-intl";
import "../consent.css";
import { DeliveryPreview, hasUnshowableMedia, type McpDeliveryPreview } from "./DeliveryPreview";
import { approvalMessages } from "./messages";
import { useAllowGuard } from "@/components/mcp/useAllowGuard";
import { Logo } from "@/components/Logo";
import { ApprovalCost } from "@/components/mcp/ApprovalCost";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useAuth } from "@/hooks/useAuth";
import { ApiError, getAuthToken } from "@/services/api";
import { decideMcpApproval, getMcpApproval, type McpApproval } from "@/services/mcpApproval";
import { NOTIFICATIONS_CHANGED_EVENT } from "@/types/notification";

const stateMessages = {
  pending: "mcp.approve.pending",
  approved: "mcp.approve.approved",
  denied: "mcp.approve.denied",
  consumed: "mcp.approve.consumed",
  expired: "mcp.approve.expired",
  revoked: "mcp.approve.revoked",
  changed: "mcp.approve.changed",
};

/** Approval-page analytics: states, reason codes and HTTP statuses only — never the preview. */
function captureApprovalFailed(
  stage: "load" | "decide",
  reason: "invalid_link" | "login_required" | "wrong_account" | "error",
  httpStatus: number | null = null
) {
  analytics.capture("mcp_approval_page_failed", { stage, reason, http_status: httpStatus });
}

/**
 * The three ways this screen can have nothing to show. They are separate because
 * each has a different way out, and the old single `error` flag offered Retry to
 * all of them — an endless loop on the two that retrying cannot fix.
 *
 * `wrong_account` is the backend's 404: the proposal exists but belongs to
 * another Postory user (`routes/mcp_approvals`). An unknown or expired proposal
 * is NOT a 404 — it answers with state `expired`.
 */
type Failure = "error" | "wrong_account" | "invalid_link";

/** The bell's unread count is module state behind this event (`useNotifications`). */
function notifyBell() {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new CustomEvent(NOTIFICATIONS_CHANGED_EVENT));
}

/**
 * `client_name` is self-declared by the connector at DCR and verified by
 * nobody, so it is displayed as plain text, capped, and never as a logo.
 */
function displayName(raw: string | null | undefined): string | null {
  const name = raw?.trim();
  if (!name) return null;
  return name.length > 60 ? `${name.slice(0, 59)}…` : name;
}

type KeyKind = "api_key";

/** A key, from the server's structured `client_kind`; an AI app (or unknown) is null. */
function keyKindOf(info: McpApproval | null): KeyKind | null {
  return info?.client_kind === "api_key" ? "api_key" : null;
}

/**
 * Lines that name who continues after a decision. Each has an `_api_key`
 * variant, so a key's request never says "your AI app".
 */
const KIND_WORDED = new Set([
  "mcp.approve.title", "mcp.approve.intro", "mcp.approve.approved", "mcp.approve.denied",
  "mcp.approve.consumed", "mcp.approve.expired", "mcp.approve.revoked", "mcp.approve.changed",
  "mcp.approve.now", "mcp.approve.settings",
]);

/** Where "Manage access" leads: a key's own tab, or the connected apps. */
const SETTINGS_HREF: Record<KeyKind | "app", string> = {
  api_key: "/settings/api-keys",
  app: "/settings/ai-apps",
};

const PROPOSAL_ID = /^[A-Za-z0-9_-]{43}$/;

/**
 * One screen per proposal: a client navigation from ?proposal=A to ?proposal=B
 * remounts it, so A's preview, failure and media state can never stand beside
 * B's Allow button (a decision always goes to the proposal whose preview is shown).
 */
export function McpApprovalScreen() {
  const proposalId = useSearchParams().get("proposal");
  return <ProposalApproval key={proposalId ?? ""} proposalId={proposalId} />;
}

/** What the server sends: the card until the proposal's id is read from the URL. */
export function McpApprovalLoading() {
  const intl = useIntl();
  const f = (id: string) => intl.formatMessage({ id, defaultMessage: approvalMessages[id] });
  return (
    <main className="mc-ground px-4 py-10">
      <div className="mx-auto flex max-w-2xl flex-col gap-6">
        <Link href="/"><Logo /></Link>
        <Card className="mc-card">
          <CardHeader><CardTitle>{f("mcp.approve.title")}</CardTitle></CardHeader>
          <CardContent className="space-y-5">
            <p className="text-sm text-muted-foreground">{f("mcp.approve.intro")}</p>
            <p role="status">{f("common.loading")}</p>
          </CardContent>
        </Card>
      </div>
    </main>
  );
}

function ProposalApproval({ proposalId }: { proposalId: string | null }) {
  const intl = useIntl();
  const { user } = useAuth();
  const [info, setInfo] = useState<McpApproval | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [mediaFailed, setMediaFailed] = useState(false);
  const [now, setNow] = useState(0);

  const login = useCallback(() => {
    const next = `/ai-apps/approve?proposal=${encodeURIComponent(proposalId || "")}`;
    window.location.replace(`/login?next=${encodeURIComponent(next)}`);
  }, [proposalId]);

  // A truncated or mangled link is its own state, not `expired`: the old copy
  // told the user to ask for a new preview when the link was simply cut.
  const invalidLink = !proposalId || !PROPOSAL_ID.test(proposalId);

  const loadFailed = useCallback((cause: unknown) => {
    const status = cause instanceof ApiError ? cause.status : null;
    if (status === 401) { captureApprovalFailed("load", "login_required", status); login(); }
    else if (status === 404) { captureApprovalFailed("load", "wrong_account", status); setFailure("wrong_account"); }
    else { captureApprovalFailed("load", "error", status); console.error("Could not load MCP delivery approval", cause); setFailure("error"); }
  }, [login]);

  const loaded = useCallback((approval: McpApproval) => {
    analytics.capture("mcp_approval_page_viewed", { state: approval.state });
    setInfo(approval);
  }, []);

  /** Retry: reloads on demand. Not the mount, which must not set state synchronously. */
  const load = useCallback(async () => {
    if (invalidLink || !proposalId) return;
    setBusy(true);
    setFailure(null);
    try { loaded(await getMcpApproval(proposalId)); }
    catch (cause) { loadFailed(cause); }
    finally { setBusy(false); }
  }, [proposalId, invalidLink, loaded, loadFailed]);

  // Load-on-mount (the `ApiKeysPanel` pattern): start the request here, write
  // state only from its callbacks, drop the answer if the page went away.
  useEffect(() => {
    if (invalidLink || !proposalId) { captureApprovalFailed("load", "invalid_link"); return; }
    if (!getAuthToken()) { captureApprovalFailed("load", "login_required"); login(); return; }
    let active = true;
    getMcpApproval(proposalId)
      .then((approval) => { if (active) loaded(approval); })
      .catch((cause) => { if (active) loadFailed(cause); });
    return () => { active = false; };
  }, [proposalId, invalidLink, login, loaded, loadFailed]);
  useEffect(() => {
    const tick = () => setNow(Date.now());
    const first = window.setTimeout(tick, 0);
    const timer = window.setInterval(tick, 1000);
    return () => { window.clearTimeout(first); window.clearInterval(timer); };
  }, []);

  const decide = async (allow: boolean) => {
    if (!proposalId) return;
    setBusy(true);
    setFailure(null);
    try {
      const decided = await decideMcpApproval(proposalId, allow);
      analytics.capture("mcp_approval_page_decided", { allow, state: decided.state });
      setInfo(decided);
      // Either way the pending-approval notification is settled: tell the bell
      // so it drops without a reload.
      notifyBell();
    }
    catch (cause) {
      const status = cause instanceof ApiError ? cause.status : null;
      if (status === 401) { captureApprovalFailed("decide", "login_required", status); login(); }
      else if (status === 404) { captureApprovalFailed("decide", "wrong_account", status); setFailure("wrong_account"); }
      else { captureApprovalFailed("decide", "error", status); console.error("Could not save MCP delivery approval", cause); setFailure("error"); }
    } finally { setBusy(false); }
  };

  const expired = info?.expires_at && now >= Date.parse(info.expires_at);
  const state = expired && (info?.state === "pending" || info?.state === "approved") ? "expired" : info?.state;
  // A batch (an `answer_replies` reply batch) lists every delivery under one decision.
  const batch = Boolean(info?.items?.length);
  // Only an `answer_replies` batch carries a spacing (`confirm_store.KIND_REPLIES`).
  // The items say WHAT is sent; without this line nothing on the page says the
  // three replies do not all go out the moment Allow is pressed - which is the
  // one thing the user is actually deciding about a reply batch.
  const spacing = typeof info?.spacing_seconds === "number" && info.spacing_seconds > 0;
  const deliveries: McpDeliveryPreview[] = info?.items?.length ? info.items : info?.preview ? [info.preview] : [];
  const keyKind = keyKindOf(info);
  const f = (id: string, values?: Record<string, string | number>) => {
    const worded = keyKind && KIND_WORDED.has(id) ? `${id}_${keyKind}` : id;
    return intl.formatMessage({ id: worded, defaultMessage: approvalMessages[worded] }, values);
  };
  // A key is worded in the viewer's language and case
  // ("…"); an AI app shows its own (capped) name.
  const keyLabel = displayName(info?.client_label);
  const appName = displayName(info?.client_name);
  const requestedBy = keyKind
    ? keyLabel ? f(`mcp.approve.requested_by_${keyKind}_named`, { name: keyLabel }) : f(`mcp.approve.requested_by_${keyKind}`)
    : appName ? f("mcp.approve.requested_by", { app: appName }) : null;
  const shownFailure: Failure | null = invalidLink ? "invalid_link" : failure;
  const allowMayClick = useAllowGuard(state === "pending");

  return (
    <main className="mc-ground px-4 py-10">
      <div className="mx-auto flex max-w-2xl flex-col gap-6">
        <Link href="/"><Logo /></Link>
        <Card className="mc-card">
          <CardHeader><CardTitle>{f("mcp.approve.title")}</CardTitle></CardHeader>
          <CardContent className="space-y-5">
            <p className="text-sm text-muted-foreground">{f("mcp.approve.intro")}</p>
            {/* Plain text through React, capped, never a logo: the name is the
                connector's own claim about itself. */}
            {requestedBy && <p className="text-sm font-medium" data-testid="approve-requested-by">{requestedBy}</p>}
            {state && <p role="status" className="mc-status">{f(stateMessages[state])}</p>}
            {!info && !shownFailure && <p role="status">{f("common.loading")}</p>}
            {shownFailure === "invalid_link" && <p role="alert">{f("mcp.approve.invalid_link")}</p>}
            {shownFailure === "wrong_account" && <div role="alert" className="space-y-3">
              {/* No Retry: the same session will 404 forever. `login()` already
                  carries `next=`, so the other account lands back here. */}
              <p>{user?.email
                ? f("mcp.approve.wrong_account_email", { email: user.email })
                : f("mcp.approve.wrong_account")}</p>
              <Button variant="outline" onClick={login}>{f("mcp.approve.switch_account")}</Button>
            </div>}
            {shownFailure === "error" && <div role="alert" className="space-y-3">
              <p>{f("mcp.approve.error")}</p>
              <Button variant="outline" disabled={busy} onClick={() => void load()}>{f("dashboard.common.retry")}</Button>
            </div>}
            {deliveries.length > 0 && <>
              {batch && <p className="text-sm font-medium">{f("mcp.approve.batch_title", { count: deliveries.length })}</p>}
              {spacing && <p className="text-sm text-muted-foreground">{f("mcp.approve.reply_spacing")}</p>}
              {deliveries.map((delivery, index) => batch
                ? <section key={`${delivery.post_id}-${index}`} aria-label={f("mcp.approve.batch_item", { n: index + 1, count: deliveries.length })} className="mc-item space-y-3 p-4">
                  <p className="text-xs font-medium text-muted-foreground">{f("mcp.approve.batch_item", { n: index + 1, count: deliveries.length })}</p>
                  <DeliveryPreview preview={delivery} f={f} onMediaError={() => setMediaFailed(true)} />
                </section>
                : <DeliveryPreview key={delivery.post_id} preview={delivery} f={f} onMediaError={() => setMediaFailed(true)} />)}
              <ApprovalCost cost={info?.cost} count={deliveries.length} batch={batch} />
              {info?.expires_at && state === "pending" && <p className="text-sm text-muted-foreground">{f("mcp.approve.expires", { time: intl.formatTime(info.expires_at, { hour: "numeric", minute: "numeric" }) })}</p>}
            </>}
            {mediaFailed && <p role="alert">{f("mcp.approve.media_error")}</p>}
            {state === "pending" && <div className="flex flex-wrap gap-3">
              <Button disabled={busy || failure !== null || mediaFailed || hasUnshowableMedia(deliveries)} onClick={() => { if (allowMayClick()) void decide(true); }}>{batch ? f("mcp.approve.allow_batch", { count: deliveries.length }) : f("mcp.approve.allow")}</Button>
              <Button variant="outline" disabled={busy} onClick={() => void decide(false)}>{f("mcp.approve.deny")}</Button>
            </div>}
            <Link href={SETTINGS_HREF[keyKind ?? "app"]} className="mc-link tap-target inline-block pointer-coarse:py-1">{f("mcp.approve.settings")}</Link>
          </CardContent>
        </Card>
      </div>
    </main>
  );
}
