"use client";

import { useIntl } from "react-intl";

import type { BandMedia } from "./bandMedia";
import type { BlockHandlers } from "./BlockButton";
import type { Board, BoardForm, BlockId } from "./board";
import { SETUP_KEY } from "./board";
import { SetupCard } from "./SetupCard";
import type { HomeSetup } from "./setupSteps";
import { LeadTile } from "./LeadTile";
import { ListPanel } from "./ListPanel";
import { MiniTile } from "./MiniTile";

/**
 * The board: ONE section, three forms side by side (band.css lays them out by
 * the band's own width) — the lead tile, the list panel, the small tiles.
 * No section heading: each tile labels itself. (Not `Board.tsx`: beside
 * `board.ts` that name is the same file on a case-insensitive disk.)
 */
export function BoardGrid({
  board,
  setup,
  media,
  handlers,
  onHide,
}: {
  board: Board;
  setup: HomeSetup | null;
  media: BandMedia;
  handlers: BlockHandlers;
  onHide: (dismissKey: string, block: BlockId, entry: string, form: BoardForm) => void;
}) {
  const intl = useIntl();
  const { lead, panel } = board;
  const card = setup && lead?.dismissKey === SETUP_KEY && panel?.kind === "checklist" ? (
    <SetupCard key={lead.id} setup={setup} lead={lead} panel={panel} media={media} handlers={handlers}
      hide={() => onHide(SETUP_KEY, "setup", lead.id, "lead")} />
  ) : null;
  return (
    <section
      className="sb-board"
      aria-label={intl.formatMessage({ id: "start.band.board.label", defaultMessage: "For you in Postory" })}
      data-testid="start-board"
      data-lead={board.lead ? "true" : "none"}
      data-panel={card ? "setup" : board.panel?.kind ?? "none"}
      data-tiles={board.tiles.length}
    >
      {card}
      {!card && board.lead && <LeadTile lead={board.lead} media={media} handlers={handlers} onHide={onHide} />}
      {!card && board.panel && <ListPanel panel={board.panel} handlers={handlers} onHide={onHide} />}
      {board.tiles.length > 0 && (
        <ul className="sb-tiles">
          {board.tiles.map((tile, position) => (
            <li key={tile.id}>
              <MiniTile tile={tile} position={position} media={media} handlers={handlers} onHide={onHide} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** While the reads are out: the same grid, three calm boxes of the same heights. */
export function BoardSkeleton() {
  return (
    <div className="sb-board" data-panel="checklist" data-tiles="2" aria-hidden data-testid="start-board-skeleton">
      <div className="sb-lead" data-placeholder />
      <div className="sb-panel" data-placeholder />
      <div className="sb-tiles" data-placeholder />
    </div>
  );
}
