"use client";

import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { Check, ChevronDown, Globe } from "lucide-react";
import { useIntl } from "react-intl";

import { Button } from "@/components/ui/button";
import { DEFAULT_LOCALE, LOCALE_NAMES, LOCALES, type Locale } from "@/lib/i18n/config";
import { splitLocale } from "@/lib/i18n/routes";
import { usePathname } from "@/lib/i18n/usePathname";
import { cn } from "@/lib/utils";

import { LocaleFlag } from "./LocaleFlag";
import { usePageHref } from "./PageLanguages";
import { useLanguage } from "./useLanguage";

/**
 * The languages as a list: links to this page's other languages where it has them (a
 * crawler follows them, a new tab opens them), buttons elsewhere.
 */
function LanguageOptions({ className, optionClassName }: { className?: string; optionClassName: string }) {
  const { locale, pending, pick } = useLanguage();
  const pageHref = usePageHref(usePathname());

  const option = (code: Locale) => {
    const current = code === locale;
    const shared = {
      lang: code,
      "aria-current": current ? ("true" as const) : undefined,
      className: cn(optionClassName, pending && pending !== code && "opacity-50"),
      children: (
        <>
          <LocaleFlag locale={code} />
          {LOCALE_NAMES[code]}
          {current && <Check aria-hidden className="ml-auto size-4 shrink-0 text-spot-text" strokeWidth={2} />}
        </>
      ),
    };
    const href = pageHref(code);
    if (href === null) return <button type="button" onClick={() => void pick(code)} {...shared} />;
    return (
      <a
        href={href}
        // A language the article lacks opens the English one, and says so.
        hrefLang={splitLocale(href).locale ?? DEFAULT_LOCALE}
        onClick={(event) => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
          event.preventDefault();
          void pick(code);
        }}
        {...shared}
      />
    );
  };

  return (
    <ul className={className}>
      {LOCALES.map((code) => (
        <li key={code}>{option(code)}</li>
      ))}
    </ul>
  );
}

/** The panel's least distance from the screen's sides; its width leaves twice this (`100vw-2rem`). */
const EDGE_PX = 16;

/**
 * The navbar's language menu: a globe and the current language's code, its list under it.
 * `iconBelowSm`: the globe alone on a phone, where the app bar's title needs the room.
 * A disclosure made by hand, not the app's Radix menu: the public header must stay light,
 * and its links must be in the page's HTML.
 */
export function LanguageSwitcher({ className, iconBelowSm = false }: { className?: string; iconBelowSm?: boolean }) {
  const intl = useIntl();
  const { locale } = useLanguage();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const listId = useId();

  // The panel hangs from the button's end, and other controls stand between that and the
  // screen's: on a phone it would run off the far side. So it slides back in, either direction.
  useLayoutEffect(() => {
    if (!open) return;
    const fit = () => {
      const panel = panelRef.current;
      if (!panel) return;
      panel.style.translate = "";
      const { left, right } = panel.getBoundingClientRect();
      const overRight = right - (document.documentElement.clientWidth - EDGE_PX);
      const shift = left < EDGE_PX ? EDGE_PX - left : overRight > 0 ? -overRight : 0;
      if (shift) panel.style.translate = `${shift}px`;
    };
    fit();
    window.addEventListener("resize", fit);
    // The button moves under an open panel: a neighbour in the bar loads in, or the picked language reads the other way.
    const grown = new ResizeObserver(fit);
    if (rootRef.current?.parentElement) grown.observe(rootRef.current.parentElement);
    const turned = new MutationObserver(fit);
    turned.observe(document.documentElement, { attributeFilter: ["dir"] });
    return () => {
      window.removeEventListener("resize", fit);
      grown.disconnect();
      turned.disconnect();
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setOpen(false);
      buttonRef.current?.focus();
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  return (
    <div
      ref={rootRef}
      className={cn("relative", className)}
      onBlur={(event) => {
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
    >
      <Button
        ref={buttonRef}
        type="button"
        variant="ghost"
        size="sm"
        data-testid="language-switcher"
        aria-expanded={open}
        aria-controls={listId}
        aria-label={intl.formatMessage({ id: "language.switch", defaultMessage: "Language: {name}" }, { name: LOCALE_NAMES[locale] })}
        onClick={() => setOpen((value) => !value)}
        className={cn("gap-1.5 px-2 text-muted-foreground hover:bg-transparent hover:text-foreground", iconBelowSm && "max-sm:w-9")}
      >
        <Globe className="size-5" strokeWidth={1.5} />
        <span className={cn("text-xs font-medium uppercase", iconBelowSm && "max-sm:hidden")}>{locale}</span>
      </Button>
      <div
        ref={panelRef}
        id={listId}
        hidden={!open}
        data-topbar-panel
        className="absolute right-0 top-full z-50 mt-1 max-h-[min(30rem,calc(100dvh-5rem))] w-[min(27rem,calc(100vw-2rem))] overflow-y-auto overscroll-contain rounded-xl border border-line2 bg-card p-1 text-card-foreground shadow-float"
      >
        <LanguageOptions className="grid grid-cols-2 sm:grid-cols-3" optionClassName="flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-3 py-2 pointer-coarse:min-h-11 text-left text-sm transition-colors hover:bg-spot-text/[0.07] aria-[current=true]:font-medium" />
      </div>
    </div>
  );
}

/** The phone drawer's language section: the current one, and every other under it. */
export function LanguageRow() {
  const intl = useIntl();
  const { locale } = useLanguage();
  const [open, setOpen] = useState(false);
  const listId = useId();
  return (
    <>
      <button type="button" className="pf-mnav-top" aria-expanded={open} aria-controls={listId} onClick={() => setOpen((value) => !value)}>
        {intl.formatMessage({ id: "language.title", defaultMessage: "Language" })}
        <span className="ml-auto flex items-center gap-2 text-[15px] font-medium text-muted-foreground">
          <LocaleFlag locale={locale} />
          {LOCALE_NAMES[locale]}
        </span>
        <ChevronDown aria-hidden strokeWidth={1.5} className={open ? "rotate-180" : undefined} />
      </button>
      <div id={listId} hidden={!open} className="border-b border-line p-2">
        <LanguageOptions
          className="grid grid-cols-2"
          optionClassName="flex min-h-11 w-full cursor-pointer items-center gap-2 rounded-lg px-3 text-left text-[15px] text-muted-foreground aria-[current=true]:bg-spot-text/[0.07] aria-[current=true]:text-spot-text [&_.lucide]:hidden"
        />
      </div>
    </>
  );
}
