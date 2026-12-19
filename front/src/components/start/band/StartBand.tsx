"use client";

import { useEffect, useRef, useState, type MouseEvent, type RefObject } from "react";
import analytics from "@/lib/analytics";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { authErrorMessage } from "@/components/auth/authErrorMessage";
import { ConnectAccountsModal } from "@/components/connectors/ConnectAccountsModal";
import { useAccessState } from "@/hooks/useAccessState";
import { useAuth } from "@/hooks/useAuth";
import { captureWhenReady } from "@/lib/analyticsReady";
import { resendVerification } from "@/services/auth";

import type { BandMedia } from "./bandMedia";
import type { ActionState, BandSeed, BlockHandlers } from "./BlockButton";
import { boardEmpty, type Board, type BoardForm, type BlockId } from "./board";
import { BoardGrid, BoardSkeleton } from "./BoardGrid";
import { ChangeEmailDialog } from "./ChangeEmailDialog";
import { StripBlock } from "./StripBlock";
import { TrySection } from "./TrySection";
import type { TryStep } from "./trySteps";
import { useStartBand } from "./useStartBand";
import "./band.css";
import "./setupCard.css";

interface StartBandProps {
  media: BandMedia;
  /** A prompt to the composer ("Try it", "Write it"); absent, those buttons go. */
  onTry?: (seed: BandSeed) => void;
  /** A "Try Postory" step's ask to the composer, with its files; absent, no section. */
  onTryStep?: (step: TryStep, prompt: string, select: [number, number] | null) => void;
  /** Called once the board is known: what sits under the band mounts then, so nothing shifts. */
  onReady?: () => void;
}

/**
 * Once per block and entry per visit, as it comes half into view:
 * `start_band_viewed` {block, entry_id, position, form}. A thing shown twice
 * (the next step as the lead and as its checklist row) counts once, the
 * lead's: its row carries no view.
 */
function useBandViews(root: RefObject<HTMLDivElement | null>, board: Board | null) {
  const seen = useRef(new Set<string>());
  useEffect(() => {
    const box = root.current;
    if (!box || !board || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(
      (entries) => {
        for (const e of entries) {
          if (!e.isIntersecting) continue;
          const el = e.target as HTMLElement | undefined;
          const block = el?.dataset?.viewBlock;
          const entry = el?.dataset?.viewEntry;
          if (!el || !block || !entry) continue;
          const key = `${block}/${entry}`;
          observer.unobserve(el);
          if (seen.current.has(key)) continue;
          seen.current.add(key);
          captureWhenReady("start_band_viewed", {
            block,
            entry_id: entry,
            position: Number(el.dataset.viewPos),
            form: el.dataset.viewForm,
          });
        }
      },
      { threshold: 0.5 },
    );
    const observe = () => box.querySelectorAll<HTMLElement>("[data-view-block]").forEach((el) => observer.observe(el));
    observe();
    // Changing the filter replaces the row without changing the board.
    const section = box.querySelector(".sb-try");
    const filters = new MutationObserver(() => {
      observer.disconnect();
      observe();
    });
    if (section) filters.observe(section, { childList: true });
    const setup = box.querySelector(".sc");
    if (setup) filters.observe(setup, { attributes: true, attributeFilter: ["data-view-entry"] });
    return () => {
      filters.disconnect();
      observer.disconnect();
    };
  }, [root, board]);
}

/**
 * The band under the start page's composer: this user's next real win with
 * Postory — the strips, then the board `pickBoard` chose (`board.ts`): the
 * lead tile, the list panel, the small tiles. While the reads it depends on
 * are out, a skeleton of the same heights holds the place. With everything
 * hidden it renders nothing (no box, no gap in the page's column).
 *
 * View mode sees the same board as a trial; whatever would act or leave Home
 * opens the plans over it instead, and skips nothing. Looking
 * (the tabs, the services, the examples' filters) and Hide stay. Connecting a
 * channel and a Try step gate themselves (`usePlanGatedOpen`, `useTryStep`).
 */
export function StartBand({ media, onTry, onTryStep, onReady }: StartBandProps) {
  const intl = useIntl();
  const { user } = useAuth();
  const { planFirst } = useAccessState();
  const { board, setup, hide, reload, skip, undo } = useStartBand();
  const [connectOpen, setConnectOpen] = useState(false);
  const [emailOpen, setEmailOpen] = useState(false);
  const [actionState, setActionState] = useState<BlockHandlers["actionState"]>({});
  const rootRef = useRef<HTMLDivElement>(null);
  useBandViews(rootRef, board);
  const ready = board !== null;
  useEffect(() => {
    if (ready) onReady?.();
  }, [ready, onReady]);

  const setAction = (state: ActionState | undefined) =>
    setActionState((prev) => ({ ...prev, resend_verification: state }));
  // "Confirm your email"'s button: the verification email again, its failure in words.
  const resend = async () => {
    if (!user) return;
    setAction("sending");
    try {
      await resendVerification(user.email);
      setAction("sent");
    } catch (error) {
      setAction(undefined);
      console.error("Failed to resend the verification email:", error);
      toast.error(
        authErrorMessage(
          intl,
          error,
          intl.formatMessage({
            id: "start.band.verify.failed",
            defaultMessage: "Couldn’t send the email. Please try again.",
          }),
        ),
      );
    }
  };

  const onClick: BlockHandlers["onClick"] = (block, entry, cta, form) =>
    analytics.capture("start_band_clicked", { block, entry_id: entry, cta, form });
  const focusAfterStep = () => {
    if (!rootRef.current?.querySelector(".sc")?.contains(document.activeElement)) return;
    requestAnimationFrame(() => {
      const root = rootRef.current;
      const next = root?.querySelector<HTMLElement>(".sc .sb-pill, .sb-board .sb-pill, .sb-try button");
      (next ?? root?.closest('[data-testid="start-scroll-area"]')?.querySelector("textarea"))?.focus({ preventScroll: true });
    });
  };
  const handlers: BlockHandlers = {
    onTry: onTry && ((seed) => {
      if (!planFirst()) onTry(seed);
    }),
    onClick,
    actionState,
    onAction: (action) => {
      if (action === "connect_account") setConnectOpen(true);
      if (action === "resend_verification") void resend();
      if (action === "change_email") {
        // The "Sent" the resend left was for the old address.
        setAction(undefined);
        setEmailOpen(true);
      }
    },
    // After an optional step changes the card, keep keyboard focus on the next action.
    onSkip: (step) => {
      onClick("setup", step, "skip", board?.lead?.id === step ? "lead" : "list");
      if (planFirst()) return;
      const rows = board?.panel?.kind === "checklist" ? board.panel.rows : [];
      skip(step, { finishes: rows.every((r) => r.id === step || r.step?.done || r.step?.skipped) });
      focusAfterStep();
    },
    onUndo: (step) => {
      onClick("setup", step, "undo", "list");
      undo(step);
      focusAfterStep();
    },
  };
  // A hidden block takes its X with it: keyboard focus moves on to the board's next control (else the band), never lost to the page.
  const onHide = (dismissKey: string, block: BlockId, entry: string, form: BoardForm) => {
    const root = rootRef.current;
    const hadFocus = !!root && root.contains(document.activeElement);
    const item = block === "try-this" ? document.activeElement?.closest("li") : null;
    const adjacent = item?.nextElementSibling ?? item?.previousElementSibling;
    const composer = root?.closest('[data-testid="start-scroll-area"]')?.querySelector("textarea");
    onClick(block, entry, "hide", form);
    // An example's Hide is its Skip.
    if (block === "try-this" && planFirst()) return;
    void hide(dismissKey);
    if (!hadFocus) return;
    requestAnimationFrame(() =>
      requestAnimationFrame(() => {
        if (block === "try-this") {
          const next = adjacent?.isConnected ? adjacent.querySelector<HTMLButtonElement>(".sb-stretch") : null;
          (next ?? root.querySelector<HTMLButtonElement>(".sb-tc .sb-stretch") ?? composer)?.focus();
        } else {
          const next = root.querySelector<HTMLElement>(".sb-board button, .sb-board a[href]");
          (next ?? composer ?? root).focus({ preventScroll: true });
        }
      }),
    );
  };

  // Every link of the band, a new one too; a waiting approval (the strip) is answered without a plan.
  const gateLinks = (event: MouseEvent<HTMLDivElement>) => {
    const link = (event.target as Element).closest("a[href]");
    if (!link || !event.currentTarget.contains(link) || link.closest(".sb-strip")) return;
    if (planFirst()) event.preventDefault();
  };

  if (board && boardEmpty(board)) return null;
  const hasBoard = !!board && (!!board.lead || !!board.panel || board.tiles.length > 0);

  return (
    <div
      ref={rootRef}
      className="sb"
      tabIndex={-1}
      data-testid="start-band"
      data-state={board ? "ready" : "loading"}
      onClickCapture={gateLinks}
    >
      {board ? (
        <>
          {board.strips.map((strip, position) => (
            <StripBlock key={strip.id} strip={strip} position={position} handlers={handlers} />
          ))}
          {hasBoard && <BoardGrid board={board} setup={setup} media={media} handlers={handlers} onHide={onHide} />}
          <TrySection media={media} setup={setup} progress={board.tries} handlers={handlers} onTry={onTryStep} onHide={onHide} />
        </>
      ) : (
        <BoardSkeleton />
      )}
      <ChangeEmailDialog open={emailOpen} onOpenChange={setEmailOpen} />
      <ConnectAccountsModal
        open={connectOpen}
        onOpenChange={setConnectOpen}
        onConnected={reload}
        entryPoint="start_setup"
      />
    </div>
  );
}
