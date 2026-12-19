"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useIntl, type IntlShape } from "react-intl";
import { Button } from "@/components/ui/button";
import { Loader2 } from "lucide-react";

import { nextGrantScopes } from "./permissions";
import { toast } from "sonner";

import type { LoopMedia } from "@/components/landing/home/homeMedia";
import { apiErrorText } from "@/lib/apiErrorText";
import {
  listGrants,
  pruneOlderGrants,
  revokeGrant,
  setAccessPaused,
  setGrantPaused,
  setRequireBrowserApproval,
  updateGrantScopes,
  type McpGrant,
  type McpGrantsResponse,
} from "@/services/mcp";

import { McpGrantCard } from "./McpGrantCard";
import { McpEmptyState } from "./McpEmptyState";
import { McpGrantGroup } from "./McpGrantGroup";
import { groupGrants } from "./aiAppFamilies";
import { McpSafetyCards } from "./McpSafetyCards";
import { McpLimitsCard, type McpLimits } from "@/components/mcp/McpLimitsCard";
import { McpFirstAsks } from "./McpFirstAsks";
import { showsConnectedAsks } from "./connectedAsks";

/**
 * A failed request's toast: what failed in the user's words as the title, and
 * why as the description — the server's reason read through `apiErrorText`
 * (its catalogue line outside English, a status line for a 500 or a network
 * error), never `error.detail` raw. The API-keys page does the same
 * (`useCreateApiKey.apiKeyErrorToast`).
 */
function failureToast(intl: IntlShape, error: unknown, fallback: string) {
  toast.error(fallback, { description: apiErrorText(error, intl) });
}

/**
 * MCP → Connected apps.
 *
 * Every control is optimistic and rolls back on failure: these are permissions,
 * and a checkbox that appears to stick while the server refused would leave
 * someone believing they had taken access away.
 *
 * The server's own answer is what the UI keeps — not the value we guessed — so
 * scopes normalised on the way in (order, the always-on drafts row) show up as
 * they are actually stored.
 */
export function McpSettings({ introLoop }: { introLoop?: LoopMedia } = {}) {
  const [grants, setGrants] = useState<McpGrant[]>([]);
  const [accessPaused, setPaused] = useState(false);
  // Both come from the same GET as the grants: the URL an app is pointed at,
  // and the pacing the server enforces on whatever it publishes.
  const [limits, setLimits] = useState<McpLimits | undefined>(undefined);
  const intl = useIntl();
  const [isLoading, setIsLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  // Pending state is PER GRANT, never one id for the whole list. With a single
  // `busyId`, starting card B re-enabled card A mid-flight and whichever
  // request settled first released BOTH cards — so two full-scope PATCHes for
  // the same grant could overlap. `updateGrantScopes` sends the WHOLE scope
  // list, so the later-arriving response wins, and a stale one can hand back a
  // permission the user has already taken away (`postory:publish` included).
  const [busyIds, setBusyIds] = useState<ReadonlySet<string>>(
    () => new Set<string>()
  );
  const [pauseBusy, setPauseBusy] = useState(false);
  const [browserApproval, setBrowserApproval] = useState(false);
  const [approvalBusy, setApprovalBusy] = useState(false);
  // The group whose "Disconnect older" is in flight.
  const [pruning, setPruning] = useState<string | null>(null);

  // The newest request number per grant. A settled request that is no longer
  // the newest for its grant writes nothing: neither its success nor its
  // rollback may overwrite what a later change already put on screen.
  const latestRequest = useRef(new Map<string, number>());
  // One promise chain per grant, so a second change to the same card queues
  // behind the first rather than racing it. Belt to the disabled card's
  // braces: a permission control should not depend on the UI being the only
  // way in.
  const grantQueue = useRef(new Map<string, Promise<void>>());

  /** Everything one GET answers, in one place: the mount and Retry share it. */
  const applyGrants = useCallback((data: McpGrantsResponse) => {
    setGrants(data.grants);
    setPaused(data.access_paused);
    setBrowserApproval(data.require_browser_approval);
    setLimits(data.limits);
    setFailed(false);
  }, []);

  const reportLoadFailure = useCallback((error: unknown) => {
    console.error("Could not load MCP connections", error);
    setFailed(true);
    failureToast(intl, error, intl.formatMessage({ id: "mcp.manage.apps_error", defaultMessage: "Could not load your connected agents." }));
  }, [intl]);

  /**
   * Retry, and anything else that reloads the page's data on demand. It is NOT
   * what runs on mount: `setIsLoading(true)` is synchronous, and an effect body
   * that calls it triggers a cascading render (`react-hooks/set-state-in-effect`).
   * On mount the flag already starts `true`, so the effect below only has to
   * clear it — which is the house pattern for a load-on-mount in this repo
   * (`settings/BillingHistory.tsx`, `settings/UsageSettings.tsx`): start the
   * request in the effect, write state only from its callbacks, and drop the
   * answer if the component unmounted first.
   */
  const load = useCallback(async () => {
    setIsLoading(true);
    try {
      applyGrants(await listGrants());
    } catch (error) {
      reportLoadFailure(error);
    } finally {
      setIsLoading(false);
    }
  }, [applyGrants, reportLoadFailure]);

  useEffect(() => {
    let active = true;
    listGrants()
      .then((data) => {
        if (active) applyGrants(data);
      })
      .catch((error) => {
        if (active) reportLoadFailure(error);
      })
      .finally(() => {
        if (active) setIsLoading(false);
      });
    return () => {
      active = false;
    };
  }, [applyGrants, reportLoadFailure]);

  const markBusy = useCallback((id: string, busy: boolean) => {
    setBusyIds((current) => {
      if (current.has(id) === busy) return current;
      const next = new Set(current);
      if (busy) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);

  /**
   * Run one mutation for one grant: queued behind that grant's previous one,
   * numbered so a stale answer can be dropped, and busy only for that card.
   *
   * `isCurrent()` is false once a newer change for the same grant has been
   * started — the newer one owns the row and the busy flag from that moment.
   */
  const runForGrant = useCallback(
    (id: string, task: (isCurrent: () => boolean) => Promise<void>) => {
      const ticket = (latestRequest.current.get(id) ?? 0) + 1;
      latestRequest.current.set(id, ticket);
      const isCurrent = () => latestRequest.current.get(id) === ticket;
      markBusy(id, true);

      const queued = (grantQueue.current.get(id) ?? Promise.resolve())
        .then(() => task(isCurrent))
        .finally(() => {
          // Only the newest request releases the card. An older one finishing
          // must never re-enable a row whose newer request is still in flight
          // — and it must never touch any other card's state.
          if (isCurrent()) markBusy(id, false);
        });

      // The stored chain must never stay rejected or the next change to this
      // card would be skipped; the returned one is faithful, so a throw the
      // task did not handle still reaches Analytics.
      grantQueue.current.set(id, queued.catch(() => {}));
      return queued;
    },
    [markBusy]
  );

  /** The row is gone: drop its queue, its ticket and its busy flag. */
  const forgetGrant = useCallback(
    (id: string) => {
      latestRequest.current.delete(id);
      grantQueue.current.delete(id);
      markBusy(id, false);
    },
    [markBusy]
  );

  // Rollback is always PER ROW, never a snapshot of the whole list: two cards
  // can be in flight at once, and restoring a captured array would undo the
  // other card's success along with this card's failure.
  const handleScopeChange = async (
    grant: McpGrant,
    scope: string,
    enabled: boolean
  ) => {
    // Unticking a row takes the rows that cannot work without it with it
    // (`permissions.nextGrantScopes`, the FE twin of `scopes.drop_unmet`): the
    // server drops them anyway, so sending them would make the card flicker
    // through a state the grant never reaches.
    const next = nextGrantScopes(grant.scopes, scope, enabled);
    setGrants((rows) =>
      rows.map((row) => (row.id === grant.id ? { ...row, scopes: next } : row))
    );
    await runForGrant(grant.id, async (isCurrent) => {
      try {
        const saved = await updateGrantScopes(grant.id, next);
        // A newer change for this grant is already on screen and already on
        // its way to the server. Taking this answer would re-grant whatever
        // the user has just unticked.
        if (!isCurrent()) return;
        setGrants((rows) =>
          rows.map((row) => (row.id === saved.id ? { ...saved, older: row.older } : row))
        );
      } catch (error) {
        if (!isCurrent()) return;
        setGrants((rows) => rows.map((row) => (row.id === grant.id ? grant : row)));
        failureToast(intl, error, intl.formatMessage({ id: "mcp.manage.scope_change_error", defaultMessage: "Could not change what this agent may do." }));
      }
    });
  };

  /**
   * Pause or resume ONE app. Through `runForGrant` like a scope change — same
   * queue, same ticket, same busy flag — so a pause and a scope change on the
   * same card cannot race, and a stale answer cannot put the card back into a
   * state the user has already left.
   */
  const handlePauseChangeForGrant = async (grant: McpGrant, paused: boolean) => {
    // Optimistic, per row. The exact stamp does not matter (the card only asks
    // whether there is one) and the server's own value replaces it.
    setGrants((rows) =>
      rows.map((row) =>
        row.id === grant.id
          ? { ...row, paused_at: paused ? new Date().toISOString() : null }
          : row
      )
    );
    await runForGrant(grant.id, async (isCurrent) => {
      try {
        const saved = await setGrantPaused(grant.id, paused);
        if (!isCurrent()) return;
        setGrants((rows) =>
          rows.map((row) => (row.id === saved.id ? { ...saved, older: row.older } : row))
        );
      } catch (error) {
        if (!isCurrent()) return;
        setGrants((rows) => rows.map((row) => (row.id === grant.id ? grant : row)));
        failureToast(intl, error, intl.formatMessage({ id: "mcp.manage.pause_app_error", defaultMessage: "Could not change this agent’s pause state." }));
      }
    });
  };

  const handleDisconnect = async (grant: McpGrant) => {
    // Where the row was, so a failed disconnect puts it back where the user is
    // looking rather than at the end of the list.
    const at = grants.findIndex((row) => row.id === grant.id);
    setGrants((rows) => rows.filter((row) => row.id !== grant.id));
    await runForGrant(grant.id, async (isCurrent) => {
      try {
        const { cancelled_schedules: cancelled } = await revokeGrant(grant.id);
        // Disconnecting also unqueues whatever the app had scheduled, and the
        // server answers with how many. The card cannot say it — this row has
        // already been removed from the list — so the toast is the only place the
        // user hears about an emptier calendar.
        const disconnected = grant.client_name
          ? intl.formatMessage({ id: "mcp.manage.app_disconnected", defaultMessage: "{name} was disconnected." }, { name: grant.client_name })
          : intl.formatMessage({ id: "mcp.manage.app_disconnected_unnamed", defaultMessage: "The agent was disconnected." });
        toast.success(
          cancelled > 0
            ? `${disconnected} ${intl.formatMessage(
                {
                  id: "mcp.manage.cancelled_schedules",
                  defaultMessage: "{count, plural, one {# queued post cancelled.} other {# queued posts cancelled.}}",
                },
                { count: cancelled }
              )}`
            : disconnected
        );
        forgetGrant(grant.id);
      } catch (error) {
        if (!isCurrent()) return;
        setGrants((rows) => {
          if (rows.some((row) => row.id === grant.id)) return rows;
          const restored = [...rows];
          restored.splice(at < 0 ? restored.length : at, 0, grant);
          return restored;
        });
        failureToast(intl, error, intl.formatMessage({ id: "mcp.manage.disconnect_error", defaultMessage: "Could not disconnect the agent." }));
      }
    });
  };

  /** One app's older connections, all at once; the server answers with the fresh list. */
  const handlePruneOlder = async (group: string) => {
    setPruning(group);
    try {
      const result = await pruneOlderGrants(group);
      applyGrants(result);
      toast.success(
        intl.formatMessage(
          { id: "mcp.manage.group_pruned", defaultMessage: "{count, plural, =0 {Nothing to disconnect: every connection was used recently.} one {# older connection disconnected.} other {# older connections disconnected.}}" },
          { count: result.revoked }
        )
      );
    } catch (error) {
      failureToast(intl, error, intl.formatMessage({ id: "mcp.manage.group_prune_error", defaultMessage: "Could not disconnect the older connections." }));
    } finally {
      setPruning(null);
    }
  };

  const handlePauseChange = async (paused: boolean) => {
    setPaused(paused);
    setPauseBusy(true);
    try {
      setPaused(await setAccessPaused(paused));
    } catch (error) {
      setPaused(!paused);
      failureToast(intl, error, intl.formatMessage({ id: "mcp.manage.pause_access_error", defaultMessage: "Could not change the AI access setting." }));
    } finally {
      setPauseBusy(false);
    }
  };

  const handleBrowserApprovalChange = async (required: boolean) => {
    setBrowserApproval(required);
    setApprovalBusy(true);
    try {
      setBrowserApproval(await setRequireBrowserApproval(required));
    } catch (error) {
      setBrowserApproval(!required);
      failureToast(intl, error, intl.formatMessage({ id: "mcp.manage.browser_approval_error", defaultMessage: "Could not change the approval setting." }));
    } finally {
      setApprovalBusy(false);
    }
  };

  // The same people a letter of the hosted edition sends here (connectedAsks.ts).
  const showConnectedAsks = showsConnectedAsks(grants, accessPaused);

  if (isLoading) {
    return (
      <div className="flex justify-center py-8">
        <Loader2 className="size-6 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (failed) {
    return <div role="alert" className="flex items-center justify-between gap-4 rounded-2xl border border-destructive/30 p-4 text-sm">
      <span>{intl.formatMessage({ id: "mcp.manage.apps_error", defaultMessage: "Could not load your connected agents." })}</span>
      <Button variant="outline" onClick={() => void load()}>{intl.formatMessage({ id: "mcp.manage.retry", defaultMessage: "Retry" })}</Button>
    </div>;
  }

  return (
    <div className="flex flex-col gap-6 pt-0">
      {grants.length === 0 && <McpEmptyState introLoop={introLoop} />}

      {/* Connected, never asked anything: the same three prompts, first on the
          page, because this is where a letter about them lands. Only when some app can answer them now — see connectedAsks.ts. */}
      {showConnectedAsks && <McpFirstAsks />}

      {/* The server URL lives on the Connect tab alone: with no app
          connected the empty state's "Connect an app" opens that tab. */}
      <McpLimitsCard limits={limits} />

      {/* The two account-wide switches. Their markup is `McpSafetyCards`; the
          state, the optimistic write and its rollback stay here. */}
      <McpSafetyCards
        browserApproval={browserApproval}
        approvalBusy={approvalBusy}
        onBrowserApprovalChange={handleBrowserApprovalChange}
        accessPaused={accessPaused}
        pauseBusy={pauseBusy}
        onPauseChange={handlePauseChange}
        hasGrants={grants.length > 0}
      />

      {/* The app list is LAST: the safety switches above it are the controls a
          user comes here to find, and a long list of apps used to push them
          below the fold. */}
      {/* One row per AI app: a re-added connector is a
          new connection, so one app can hold several. */}
      {groupGrants(grants).map((group) => (
        <McpGrantGroup
          key={group.key}
          group={group}
          pruneBusy={pruning === group.key}
          onPruneOlder={() => handlePruneOlder(group.key)}
          renderCard={(grant) => (
            <McpGrantCard
              key={grant.id}
              grant={grant}
              accessPaused={accessPaused}
              busy={busyIds.has(grant.id)}
              onScopeChange={(scope, enabled) =>
                handleScopeChange(grant, scope, enabled)
              }
              onPauseChange={(paused) => handlePauseChangeForGrant(grant, paused)}
              onDisconnect={() => handleDisconnect(grant)}
            />
          )}
        />
      ))}
    </div>
  );
}
