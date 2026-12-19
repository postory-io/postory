/**
 * What a post format looks like, drawn in a few lines: one sentence, joined cards, a
 * numbered list; Auto and an unknown format are a plain post. Decorative: the option names it.
 */
export function FormatGlyph({ slug }: { slug: string }) {
  return (
    <svg width="40" height="30" viewBox="0 0 40 30" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" aria-hidden>
      {slug === "one_liner" ? (
        <>
          <rect x="1" y="1" width="38" height="28" rx="5" opacity=".45" />
          <path d="M8 15h24" strokeWidth="3" />
        </>
      ) : slug === "thread" ? (
        <>
          <rect x="9" y="1" width="30" height="8" rx="3" />
          <rect x="9" y="11" width="30" height="8" rx="3" opacity=".7" />
          <rect x="9" y="21" width="30" height="8" rx="3" opacity=".45" />
          <path d="M4 5v20" opacity=".6" />
          <circle cx="4" cy="5" r="1.6" fill="currentColor" stroke="none" />
          <circle cx="4" cy="15" r="1.6" fill="currentColor" stroke="none" />
          <circle cx="4" cy="25" r="1.6" fill="currentColor" stroke="none" />
        </>
      ) : slug === "listicle" ? (
        <>
          <rect x="1" y="1" width="38" height="28" rx="5" opacity=".45" />
          <path d="M14 8.5h18M14 15h14M14 21.5h18" />
          <circle cx="8.5" cy="8.5" r="1.6" fill="currentColor" stroke="none" />
          <circle cx="8.5" cy="15" r="1.6" fill="currentColor" stroke="none" />
          <circle cx="8.5" cy="21.5" r="1.6" fill="currentColor" stroke="none" />
        </>
      ) : (
        <>
          <rect x="1" y="1" width="38" height="28" rx="5" strokeDasharray={slug === "" ? "4 4" : undefined} opacity=".6" />
          <path d="M8 10.5h24M8 19.5h15" />
        </>
      )}
    </svg>
  );
}
