import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { JsonLd } from "@/components/seo/JsonLd";

import { apiOperations } from "../../apiDocs";
import { ReferenceTag } from "../../ApiReference";
import { DocsArticle } from "../../DocsArticle";
import { docsBreadcrumbs, docsMetadata, tagDescription } from "../../docsMetadata";
import { referenceTags } from "../../docsNav";
import { tagHref, tagNameEn } from "../../docsRoutes";

/** One page per contract tag; a tag the contract does not have is a 404. */
export const dynamicParams = false;

export function generateStaticParams(): { tag: string }[] {
  return referenceTags().map(({ slug }) => ({ tag: slug }));
}

function entryOf(slug: string) {
  return referenceTags().find((entry) => entry.slug === slug);
}

function tagOf(slug: string): string | undefined {
  return entryOf(slug)?.tag;
}

export async function generateMetadata({ params }: { params: Promise<{ tag: string }> }): Promise<Metadata> {
  const entry = entryOf((await params).tag);
  if (!entry) return {};
  return docsMetadata({
    path: tagHref(entry.tag),
    title: `${tagNameEn(entry.tag)} – Postory API reference`,
    description: tagDescription(entry.tag, entry.count),
  });
}

export default async function ReferenceTagRoute({ params }: { params: Promise<{ tag: string }> }) {
  const tag = tagOf((await params).tag);
  if (!tag) notFound();
  const operations = apiOperations().filter((op) => op.tag === tag);
  return (
    <>
      <JsonLd
        data={docsBreadcrumbs([
          { name: "API reference", path: "/docs/api/reference" },
          { name: tagNameEn(tag), path: tagHref(tag) },
        ])}
      />
      <DocsArticle tag={tag} toc>
        <ReferenceTag tag={tag} operations={operations} />
      </DocsArticle>
    </>
  );
}
