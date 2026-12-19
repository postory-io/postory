"use client";

import Image from "next/image";
import { useIntl } from "react-intl";
import { RiTwitterXFill } from "@/components/ui/reactIconsSubset";
import { TESTIMONIALS, type Testimonial } from "@/components/social-proof/testimonials";

/**
 * The wall's two columns: every quote in each, the second column starting
 * halfway through the list, so the two never show the same card side by side.
 * Each column holds all quotes so one copy stays taller than the wall (the
 * loop slides by one copy).
 */
const OFFSET = Math.ceil(TESTIMONIALS.length / 2);
const WALL_COLUMNS: readonly Testimonial[][] = [
  [...TESTIMONIALS],
  [...TESTIMONIALS.slice(OFFSET), ...TESTIMONIALS.slice(0, OFFSET)],
];

/** One quote card (frame.css `.pf-voice`, the landing's): the name links to the post. */
function WallCard({ v, hidden }: { v: Testimonial; hidden: boolean }) {
  return (
    <article className="pf-voice">
      <div className="hd">
        <Image src={`/images/loved_by_ava/${v.avatar}`} alt="" width={30} height={30} sizes="30px" />
        <span className="who">
          <a href={v.href} target="_blank" rel="noopener noreferrer" tabIndex={hidden ? -1 : undefined}>
            <b>{v.name}</b>
          </a>
          <span>{v.handle}</span>
        </span>
        <RiTwitterXFill aria-hidden="true" />
      </div>
      <p>{v.quote}</p>
    </article>
  );
}

/**
 * The creators' quotes as a moving wall: two columns sliding vertically in
 * opposite directions at different speeds, each column's cards rendered twice
 * so a slide by one copy loops seamlessly. Only the first column's first copy
 * is read out and tabbable — every quote once; the rest is aria-hidden.
 * Hover pauses it, keyboard focus stops it, reduced motion holds it still
 * (auth-frame.css `.pa-wall`).
 */
function TestimonialWall() {
  return (
    <div className="pa-wall">
      {WALL_COLUMNS.map((column, index) => (
        <div key={index} className="pa-col" aria-hidden={index > 0 || undefined}>
          <div className={index ? "trk rev" : "trk"}>
            {[false, true].map((copy) => {
              const hidden = index > 0 || copy;
              return (
                <div key={copy ? "copy" : "main"} className="grp" aria-hidden={(index === 0 && copy) || undefined}>
                  {column.map((v) => (
                    <WallCard key={v.href} v={v} hidden={hidden} />
                  ))}
                </div>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}

/**
 * The left half of the sign-in pages: one display line, a quiet
 * "Loved by creators" label, then the creators' real quotes from X moving as
 * a wall to the column's foot (little text, no pitch).
 * Styles: `auth-frame.css` (`.pa-show`) over frame.css's `.pf-voice` cards.
 */
export function AuthShowcase() {
  const intl = useIntl();
  return (
    <aside className="pa-show">
      <div className="pa-show-in">
        <h2 className="pa-head-line">
          {intl.formatMessage({
            id: "auth.showcase.headline_lead",
            defaultMessage: "Take your social media",
          })}{" "}
          <em>
            {intl.formatMessage({
              id: "auth.showcase.headline_accent",
              defaultMessage: "into the AI age.",
            })}
          </em>
        </h2>
        {TESTIMONIALS.length > 0 && <section className="pa-voices" aria-labelledby="pa-voices-title">
          <h3 id="pa-voices-title" className="pa-voices-hd">
            {intl.formatMessage({
              id: "auth.showcase.loved_by",
              defaultMessage: "Loved by creators",
            })}
          </h3>
          <TestimonialWall />
        </section>}
      </div>
    </aside>
  );
}
