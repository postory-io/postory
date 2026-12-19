import type { ReactNode } from "react";

/** One `/docs/api` section: an anchored heading and its body. */
export function DocsSection({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section id={id} aria-labelledby={`${id}-title`} className="ad-sec">
      <h2 id={`${id}-title`}>
        {title}
      </h2>
      {children}
    </section>
  );
}
