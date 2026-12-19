"use client";

/**
 * The `type` an inline boot script carries: none (JavaScript) in server HTML,
 * `text/plain` once React renders it in the browser.
 *
 * A boot script only ever runs from the server HTML, before hydration. When
 * React creates a `<script>` on the client it never executes it, and React 19
 * says so with "Encountered a script tag while rendering React component".
 * That happens whenever Next renders the whole document on the client — every
 * nested `notFound()` (a page whose id or token is unknown) is served as
 * Next's `__next_error__` shell and rendered with `createRoot`, dev and prod
 * alike. A non-JavaScript type is a
 * data block React does not warn about, and the script was inert there anyway.
 *
 * On hydration the server element keeps its own attributes (React does not
 * patch them), so the script that already ran is untouched;
 * `suppressHydrationWarning` silences the `type` difference.
 */
export function clientInertScriptType(): "text/plain" | undefined {
  return typeof window === "undefined" ? undefined : "text/plain";
}

interface BootScriptProps {
  code: string;
}

export function BootScript({ code }: BootScriptProps) {
  return (
    <script
      suppressHydrationWarning
      type={clientInertScriptType()}
      dangerouslySetInnerHTML={{ __html: code }}
    />
  );
}
