import type { CSSProperties } from "react";

/**
 * YouTube's official icon (brand.youtube, yt_icon_white_digital): the rounded play
 * button with the triangle knocked out, so the colour behind it shows. One shape for
 * every place the app draws YouTube's mark (badge, nav, blog author links); it takes
 * the text colour.
 */
export function YouTubeIcon({ className, style }: { className?: string; style?: CSSProperties }) {
  return (
    <svg viewBox="0 0 24 24" width="1em" height="1em" fill="currentColor" className={className} style={style} aria-hidden>
      <path
        fillRule="evenodd"
        d="M10.006 15.002L10.006 8.998L15.192 11.993ZM21.576 7.186C21.343 6.324 20.685 5.652 19.809 5.419C18.26 4.995 11.993 4.995 11.993 4.995C11.993 4.995 5.74 4.995 4.191 5.419C3.329 5.652 2.657 6.324 2.409 7.186C2 8.735 2 11.993 2 11.993C2 11.993 2 15.251 2.409 16.814C2.657 17.661 3.329 18.348 4.191 18.581C5.74 19.005 11.993 19.005 11.993 19.005C11.993 19.005 18.26 19.005 19.809 18.581C20.685 18.348 21.343 17.661 21.576 16.814C22 15.251 22 11.993 22 11.993C22 11.993 22 8.735 21.576 7.186Z"
      />
    </svg>
  );
}
