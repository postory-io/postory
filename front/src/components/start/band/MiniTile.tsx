"use client";

import { useIntl } from "react-intl";

import Image from "next/image";

import { Hint } from "@/components/ui/tooltip";

import { loopRatio, type BandMedia } from "./bandMedia";
import { BlockButton, type BlockHandlers } from "./BlockButton";
import { bandValues, type BoardForm, type BlockId, type MiniTile as Tile, type TileThumb } from "./board";
import { EyebrowText, HideX, viewAttrs } from "./parts";

/** A tile's photo, where an app screenshot would not read at a tile's size. */
function ThumbArt({ thumb }: { thumb: TileThumb }) {
  return <Image src={thumb.photo} alt="" fill sizes="168px" className="object-cover" />;
}

/**
 * A small tile: its label ("New" or its kind), a title and two lines at the
 * left, its loop's poster as a still at the right, whole in its own frame
 * (16:10 or 4:3; no video here) — or, where that screenshot would not read
 * at this size, a photo (`thumb`). The
 * whole tile is the button: its title's hit area stretches over it.
 */
export function MiniTile({
  tile,
  position,
  media,
  handlers,
  onHide,
}: {
  tile: Tile;
  position: number;
  media: BandMedia;
  handlers: BlockHandlers;
  onHide: (dismissKey: string, block: BlockId, entry: string, form: BoardForm) => void;
}) {
  const intl = useIntl();
  const title = intl.formatMessage(tile.title, bandValues(intl, tile.title));
  const poster = media[tile.media].poster;
  return (
    <article
      className="sb-mini"
      data-tone={tile.kind}
      data-testid="start-tile"
      data-id={tile.id}
      {...viewAttrs(tile.block, tile.id, position, "tile")}
    >
      <div className="sb-mini-tx">
        <p className="sb-eyebrow">
          <EyebrowText eyebrow={tile.eyebrow} />
        </p>
        <Hint content={title} clipped tapToOpen={false}>
          <h3 className="sb-mini-title">
            <BlockButton block={tile.block} entry={tile.id} form="tile" cta={tile.cta} handlers={handlers} variant="stretch">
              {title}
            </BlockButton>
          </h3>
        </Hint>
        <p className="sb-mini-line">{intl.formatMessage(tile.line, bandValues(intl, tile.line))}</p>
      </div>
      <div className="sb-thumb" data-ratio={loopRatio(tile.media)} aria-hidden>
        {tile.thumb ? (
          <ThumbArt thumb={tile.thumb} />
        ) : poster ? (
          // eslint-disable-next-line @next/next/no-img-element -- the loop's own versioned poster, a still the motion designer exports
          <img src={poster} alt="" loading="lazy" decoding="async" />
        ) : null}
      </div>
      {tile.dismissKey && (
        <span className="sb-mini-x">
          <HideX small onHide={() => onHide(tile.dismissKey!, tile.block, tile.id, "tile")} />
        </span>
      )}
    </article>
  );
}
