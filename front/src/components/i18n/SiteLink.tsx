"use client";

import Link from "next/link";
import type { ComponentProps } from "react";

import { localizeHref } from "@/lib/i18n/routes";

import { useLocale } from "./useSiteText";

/**
 * next/link for the public site: `href="/pricing"` opens `/es/pricing` on a Spanish page.
 * A page with no translation (the blog, the app) keeps its one URL.
 */
export default function SiteLink({ href, ...rest }: ComponentProps<typeof Link>) {
  const locale = useLocale();
  return <Link href={typeof href === "string" ? localizeHref(href, locale) : href} {...rest} />;
}
