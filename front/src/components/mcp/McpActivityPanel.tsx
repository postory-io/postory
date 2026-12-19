"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useIntl, type IntlShape } from "react-intl";
import { Activity, ChevronDown, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { listMcpActivity, type McpActivity, type McpActivityEvent } from "@/services/mcp";
import { postsListPostUrl } from "@/lib/postsListUrl";
import { AiClientLogo } from "./AiClientLogo";
import { resolveClient } from "./clientIdentity";
import { McpActivityReplies, accountDataHref } from "./McpActivityReplies";
import { ActivityCredits } from "@/components/mcp/ActivityCredits";

const RESULTS = ["ok", "error", "refused", "denied", "rate_limited", "timeout"];

/** Postory's own failures: the only results shown in the destructive colour
 * (`back/app/mcp/errors.ERROR_STATUSES`). A refusal, denial or rate limit is an
 * answer, not an error. */
const FAILURES = ["error", "timeout"];

type ClientRow = Pick<McpActivityEvent, "client_name" | "client_kind" | "client_label">;

/**
 * Who made a call: an AI app by its raw self-declared name (this is the audit
 * log, and two connections of one app differ only by it); an API key
 * as "API key · n8n" in the viewer's language, on the MCP mark.
 */
function clientShown(row: ClientRow, intl: IntlShape): { name: string | null; brandKey?: "mcp" } {
  if (row.client_kind === "api_key") {
    return { name: resolveClient({ kind: row.client_kind, label: row.client_label }, intl).label, brandKey: "mcp" };
  }
  return { name: row.client_name ?? null };
}

/**
 * Literal catalogue ids, never one assembled from a key: the locale checker
 * (`locales/callSites.test.ts`) finds a key only by its full name in the source,
 * so an assembled id reads as an unused key.
 */
const RESULT_LABEL: Record<string, string> = {
  ok: "mcp.manage.ok",
  error: "mcp.manage.error",
  refused: "mcp.manage.refused",
  denied: "mcp.manage.denied",
  rate_limited: "mcp.manage.rate_limited",
  timeout: "mcp.manage.timeout",
};

/**
 * "No filter" as a value. A Radix `SelectItem` cannot carry the empty string —
 * that is how it spells "nothing selected" — so the unfiltered choice needs a
 * sentinel of its own, translated back to "" before it reaches the query.
 */
const ALL = "__all__";

export function McpActivityPanel() {
  const params = useSearchParams();
  const intl = useIntl();
  const f = (id: string, values?: Record<string, string | number>) => intl.formatMessage({ id }, values);
  const clientId = params.get("app") || "";
  const tool = params.get("tool") || "";
  const result = params.get("result") || "";
  const status = RESULTS.includes(result) ? result : "";
  const [data, setData] = useState<McpActivity | null>(null);
  const [busy, setBusy] = useState(true);
  const [failed, setFailed] = useState(false);
  const [failedCursor, setFailedCursor] = useState<string>();
  const request = useRef(0);

  const load = useCallback(async (before?: string) => {
    const ticket = ++request.current;
    setBusy(true);
    setFailed(false);
    setFailedCursor(before);
    if (!before) setData(null);
    try {
      const response = await listMcpActivity({ client_id: clientId, tool, status, before });
      if (ticket !== request.current) return;
      setData(current => before && current ? { ...response, events: [...current.events, ...response.events] } : response);
    } catch (error) {
      if (ticket !== request.current) return;
      console.error("Could not load MCP activity", error);
      setFailed(true);
    } finally { if (ticket === request.current) setBusy(false); }
  }, [clientId, tool, status]);

  // A filter change resets the list while rendering (React's "adjust state when
  // a prop changes"); the effect itself only fetches and writes from the
  // promise's callbacks (`react-hooks/set-state-in-effect`). A newer request —
  // the next filter, Refresh, More — bumps the ticket, so a late answer drops.
  const filterKey = `${clientId}|${tool}|${status}`;
  const [shownKey, setShownKey] = useState(filterKey);
  if (shownKey !== filterKey) {
    setShownKey(filterKey);
    setData(null);
    setBusy(true);
    setFailed(false);
    setFailedCursor(undefined);
  }
  useEffect(() => {
    const ticket = ++request.current;
    listMcpActivity({ client_id: clientId, tool, status })
      .then(response => { if (ticket === request.current) setData(response); })
      .catch(error => {
        if (ticket !== request.current) return;
        console.error("Could not load MCP activity", error);
        setFailed(true);
      })
      .finally(() => { if (ticket === request.current) setBusy(false); });
  }, [clientId, tool, status]);

  const setFilter = (key: string, value: string) => {
    const next = new URLSearchParams(params.toString());
    if (value) next.set(key, value); else next.delete(key);
    window.history.replaceState(null, "", `/settings/ai-apps?${next}`);
  };
  const clear = () => window.history.replaceState(null, "", "/settings/ai-apps?tab=activity");
  const filtered = Boolean(clientId || tool || status);

  return (
    <div className="space-y-5">
      <div className="flex items-start justify-between gap-3">
        <p className="text-sm text-muted-foreground">{f("mcp.manage.activity_intro", { days: data?.retention_days ?? 180 })}</p>
        <Button variant="outline" size="sm" disabled={busy} onClick={() => void load()}>{f("mcp.manage.refresh")}</Button>
      </div>
      {/* The app's own Select, not a bare `<select>`: the native control drew
          the browser's menu over the workspace and ignored the palette. The
          field that filters by app is still populated from the response, so
          a value the current page has not seen yet keeps a row of its own. */}
      <div className="flex flex-wrap items-end gap-3">
        <div className="min-w-[190px] flex-1 space-y-1.5">
          <Label htmlFor="mcp-activity-app" className="text-xs text-muted-foreground">{f("mcp.manage.app_filter")}</Label>
          <Select value={clientId || ALL} onValueChange={value => setFilter("app", value === ALL ? "" : value)}>
            <SelectTrigger id="mcp-activity-app" className="w-full"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>{f("mcp.manage.all_apps")}</SelectItem>
              {clientId && !data?.apps.some(app => app.client_id === clientId) && <SelectItem value={clientId}>{clientId}</SelectItem>}
              {data?.apps.map(app => {
                const shown = clientShown(app, intl);
                return <SelectItem key={app.client_id} value={app.client_id}><span className="flex min-w-0 items-center gap-2"><AiClientLogo clientName={shown.name} brandKey={shown.brandKey} size="xs" /><span className="truncate">{shown.name || app.client_id}{app.connected ? "" : ` (${f("mcp.manage.disconnected")})`}</span></span></SelectItem>;
              })}
            </SelectContent>
          </Select>
        </div>
        <div className="min-w-[190px] flex-1 space-y-1.5">
          <Label htmlFor="mcp-activity-tool" className="text-xs text-muted-foreground">{f("mcp.manage.tool_filter")}</Label>
          <Select value={tool || ALL} onValueChange={value => setFilter("tool", value === ALL ? "" : value)}>
            <SelectTrigger id="mcp-activity-tool" className="w-full"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>{f("mcp.manage.all_tools")}</SelectItem>
              {tool && !data?.tools.includes(tool) && <SelectItem value={tool}>{tool}</SelectItem>}
              {data?.tools.map(name => <SelectItem key={name} value={name}><span className="font-mono text-[13px]">{name}</span></SelectItem>)}
            </SelectContent>
          </Select>
        </div>
        <div className="min-w-[190px] flex-1 space-y-1.5">
          <Label htmlFor="mcp-activity-result" className="text-xs text-muted-foreground">{f("mcp.manage.result_filter")}</Label>
          <Select value={status || ALL} onValueChange={value => setFilter("result", value === ALL ? "" : value)}>
            <SelectTrigger id="mcp-activity-result" className="w-full"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>{f("mcp.manage.all_results")}</SelectItem>
              {RESULTS.map(value => <SelectItem key={value} value={value}>{f(RESULT_LABEL[value])}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>
        {filtered && <Button variant="ghost" className="h-10 shrink-0" onClick={clear}>{f("mcp.manage.clear")}</Button>}
      </div>
      {failed && <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-destructive/30 bg-destructive/5 p-4 text-sm">
        <p>{f("mcp.manage.activity_error")}</p><Button variant="outline" disabled={busy} onClick={() => void load(failedCursor)}>{f("mcp.manage.retry")}</Button>
      </div>}
      {busy && !data && <div className="flex justify-center py-12" role="status"><Loader2 className="size-5 animate-spin" /><span className="sr-only">{intl.formatMessage({ id: "common.loading" })}</span></div>}
      {data && data.events.length === 0 && <div className="rounded-2xl border border-dashed px-6 py-12 text-center">
        <Activity className="mx-auto mb-3 size-7 text-muted-foreground" />
        <h2 className="font-medium">{f(filtered ? "mcp.manage.no_matches" : "mcp.manage.no_activity")}</h2>
        <p className="mt-2 text-sm text-muted-foreground">{f(filtered ? "mcp.manage.no_matches_hint" : "mcp.manage.no_activity_hint")}</p>
      </div>}
      {Boolean(data?.events.length) && <div className="divide-y overflow-hidden rounded-2xl border">
        {data!.events.map(event => <ActivityRow key={event.id} event={event} />)}
      </div>}
      {data?.next_cursor && <div className="flex justify-center"><Button variant="outline" disabled={busy} onClick={() => void load(data.next_cursor!)}>{busy && <Loader2 className="mr-2 size-4 animate-spin" />}{f("mcp.manage.more")}</Button></div>}
      <p className="text-xs leading-relaxed text-muted-foreground">{f("mcp.manage.privacy")}</p>
    </div>
  );
}

function ActivityRow({ event }: { event: McpActivityEvent }) {
  const intl = useIntl();
  const f = (id: string, values?: Record<string, string | number>) => intl.formatMessage({ id }, values);
  const settings = ["SETTINGS", "AUTH"].includes(event.tool_class);
  const shown = clientShown(event, intl);
  // What the call acted on. `target_post_id` is the Postory
  // post/draft the tool touched, so the row can go straight to it.
  // An `answer_replies` row's post is a reply, which the Drafts page no longer
  // lists: it points at the account's Received replies tab instead.
  const replies = event.replies ?? null;
  const dataHref = event.tool === "answer_replies" ? accountDataHref(replies) : null;
  const draftId = event.tool === "answer_replies" ? null : event.target_post_id;
  const targets = [
    ["mcp.manage.event_id", event.id], ["mcp.manage.client_id", event.client_id], ["mcp.manage.grant_id", event.grant_id],
    ["mcp.manage.error_code", event.error_code], ["mcp.manage.post_id", event.target_post_id],
    ["mcp.manage.task_id", event.target_publish_task_id], ["mcp.manage.schedule_id", event.target_scheduled_post_id],
  ];
  return (
    <details className="group bg-card open:bg-muted/20">
      <summary className="flex cursor-pointer list-none items-start gap-3 px-4 py-4 marker:hidden hover:bg-muted/40 [&::-webkit-details-marker]:hidden">
        <ChevronDown className="mt-1 size-4 shrink-0 text-muted-foreground transition-transform group-open:rotate-180" />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="break-all font-mono text-sm font-medium">{event.tool}</span>
            <Badge variant={FAILURES.includes(event.status) ? "destructive" : event.status === "ok" ? "secondary" : "outline"}>{RESULTS.includes(event.status) ? f(RESULT_LABEL[event.status]) : event.status}</Badge>
            {settings && <span className="text-xs text-muted-foreground">{f("mcp.manage.access_change")}</span>}
          </div>
          {/* `clientShown`: the raw self-declared name, or the key's kind and name. */}
          <p className="mt-1 flex min-w-0 items-center gap-1.5 text-sm text-muted-foreground" data-testid="mcp-activity-client">
            {(shown.name || event.client_id) && <AiClientLogo clientName={shown.name} brandKey={shown.brandKey} size="xs" />}
            <span className="break-all">{shown.name || event.client_id || f("mcp.manage.account")}</span>
          </p>
          <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
            <time dateTime={event.created_at}>{intl.formatDate(event.created_at, { dateStyle: "medium", timeStyle: "medium" })}</time>
            {!settings && <span>{event.latency_ms == null ? f("mcp.manage.duration_unknown") : f("mcp.manage.duration", { ms: event.latency_ms })}</span>}
            <ActivityCredits metadata={event.metadata} />
            {/* Inside a `<summary>`: without `stopPropagation` the click that
                follows the link also toggles the row open behind it. */}
            {draftId && <Link href={postsListPostUrl(draftId)} data-testid="mcp-activity-draft" className="text-spot-text hover:underline" onClick={click => click.stopPropagation()}>{f("mcp.manage.open_draft")}</Link>}
            {dataHref && <Link href={dataHref} data-testid="mcp-activity-account-data" className="text-spot-text hover:underline" onClick={click => click.stopPropagation()}>{f("mcp.manage.view_account_data")}</Link>}
          </div>
          {replies && <McpActivityReplies replies={replies} />}
        </div>
        <span className="mt-0.5 hidden text-xs text-muted-foreground sm:block">{f("mcp.manage.details")}</span>
      </summary>
      <div className="border-t px-4 py-4 sm:pl-11">
        <dl className="grid gap-x-5 gap-y-2 text-xs sm:grid-cols-[auto_1fr]">
          {targets.filter(([, value]) => value).map(([key, value]) => <div key={key} className="contents"><dt className="text-muted-foreground">{f(key!)}</dt><dd className="break-all font-mono">{value}</dd></div>)}
          {Object.entries(event.metadata).map(([key, value]) => <div key={key} className="contents"><dt className="break-all text-muted-foreground">{key.replaceAll("_", " ")}</dt><dd className="break-all font-mono">{String(value)}</dd></div>)}
        </dl>
      </div>
    </details>
  );
}
