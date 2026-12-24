import type { IconBaseProps } from "react-icons";

/** Grok Bot's face for a page's hero tile: `BrandMark`'s white sphere and two capsule eyes, on no ground. */
export function GrokBotMark({ className }: IconBaseProps) {
  return (
    <svg viewBox="0 0 24 24" className={className} width="1em" height="1em" aria-hidden="true" focusable="false">
      <circle cx="12" cy="12" r="11" fill="#F2F2F2" />
      <rect x="-1.6" y="-2.8" width="3.2" height="5.6" rx="1.6" fill="#111" transform="translate(8.6 12.4) rotate(-30)" />
      <rect x="-1.6" y="-2.8" width="3.2" height="5.6" rx="1.6" fill="#111" transform="translate(14.2 9.4) rotate(-30)" />
    </svg>
  );
}
