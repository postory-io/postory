import type { ReactNode } from "react";

import type { Locale } from "@/lib/i18n/config";
import { cn } from "@/lib/utils";

const rows = (...colors: string[]) => colors.map((fill, i) => <path key={i} fill={fill} d={`M0 ${(15 / colors.length) * i}h21v${15 / colors.length}H0z`} />);
const columns = (...colors: string[]) => colors.map((fill, i) => <path key={i} fill={fill} d={`M${7 * i} 0h7v15h-7z`} />);
const star = (x: number, y: number, size: number, turn = 0) => (
  <path key={`${x} ${y}`} d="M0.00 -1.00L0.22 -0.31L0.95 -0.31L0.36 0.12L0.59 0.81L0.00 0.38L-0.59 0.81L-0.36 0.12L-0.95 -0.31L-0.22 -0.31z" transform={`translate(${x} ${y}) rotate(${turn}) scale(${size})`} />
);

/** 21×15 drawings: Windows shows no emoji flags. A flag's colours are its own, in both themes. */
const FLAGS: Record<Locale, ReactNode> = {
  en: (
    <>
      <path fill="#fff" d="M0 0h21v15H0z" />
      <path stroke="#b22234" strokeWidth="1.154" d="M0 .577h21M0 2.885h21M0 5.192h21M0 7.5h21M0 9.808h21M0 12.115h21M0 14.423h21" />
      <path fill="#3c3b6e" d="M0 0h9.5v8.077H0z" />
      <path stroke="#fff" strokeWidth="1" strokeLinecap="round" strokeDasharray="0 2" d="M1.75 1.5h7M2.75 3.2h5M1.75 4.9h7M2.75 6.6h5" />
    </>
  ),
  es: (
    <>
      <path fill="#aa151b" d="M0 0h21v15H0z" />
      <path fill="#f1bf00" d="M0 3.75h21v7.5H0z" />
      <path fill="#aa151b" d="M4.5 5.75h3v2.6a1.5 1.5 0 0 1-3 0z" />
    </>
  ),
  de: rows("#000", "#d00", "#ffce00"),
  fr: columns("#0055a4", "#fff", "#ef4135"),
  it: columns("#009246", "#fff", "#ce2b37"),
  pt: (
    <>
      <path fill="#009b3a" d="M0 0h21v15H0z" />
      <path fill="#fedf00" d="M10.5 1.6 19 7.5l-8.5 5.9L2 7.5z" />
      <circle cx="10.5" cy="7.5" r="3.4" fill="#002776" />
      <path fill="none" stroke="#fff" strokeWidth=".8" d="M7.3 6.7c2.4-.4 4.7.3 6.5 1.9" />
    </>
  ),
  nl: rows("#ae1c28", "#fff", "#21468b"),
  pl: rows("#fff", "#dc143c"),
  cs: (
    <>
      {rows("#fff", "#d7141a")}
      <path fill="#11457e" d="m0 0 10.5 7.5L0 15z" />
    </>
  ),
  uk: rows("#0057b7", "#ffd700"),
  ru: rows("#fff", "#0039a6", "#d52b1e"),
  tr: (
    <>
      <path fill="#e30a17" d="M0 0h21v15H0z" />
      <circle cx="7.5" cy="7.5" r="3.75" fill="#fff" />
      <circle cx="8.45" cy="7.5" r="3" fill="#e30a17" />
      <g fill="#fff">{star(12.1, 7.5, 1.8, -90)}</g>
    </>
  ),
  he: (
    <>
      <path fill="#fff" d="M0 0h21v15H0z" />
      <path fill="#0038b8" d="M0 1.5h21v2.2H0zM0 11.3h21v2.2H0z" />
      <path fill="none" stroke="#0038b8" strokeWidth=".65" d="m10.5 4.9 2.25 3.9h-4.5zM10.5 10.1 8.25 6.2h4.5z" />
    </>
  ),
  ar: (
    <>
      <path fill="#006c35" d="M0 0h21v15H0z" />
      <path fill="none" stroke="#fff" strokeWidth=".9" strokeLinecap="round" d="M5 4.2v2.3c0 1 1.6 1 1.6 0V4.6M8.4 4v3.2M10 5.2c0 2.6 2.6 2.4 2.6.2M14.2 4v3.2M16 4.6c.2 2.4-.6 2.6-1.2 2.6M5.5 11h9.8M14.2 10v2" />
    </>
  ),
  id: rows("#ce1126", "#fff"),
  vi: (
    <>
      <path fill="#da251d" d="M0 0h21v15H0z" />
      <g fill="#ff0">{star(10.5, 7.9, 4.5)}</g>
    </>
  ),
  th: (
    <>
      <path fill="#a51931" d="M0 0h21v15H0z" />
      <path fill="#fff" d="M0 2.5h21v10H0z" />
      <path fill="#2d2a4a" d="M0 5h21v5H0z" />
    </>
  ),
  zh: (
    <>
      <path fill="#de2910" d="M0 0h21v15H0z" />
      <g fill="#ffde00">{[star(3.9, 4, 2.4), star(7.6, 1.7, 0.9, 20), star(9.1, 3.3, 0.9, 45), star(9.1, 5.5, 0.9), star(7.6, 7.1, 0.9, 20)]}</g>
    </>
  ),
  ja: (
    <>
      <path fill="#fff" d="M0 0h21v15H0z" />
      <circle cx="10.5" cy="7.5" r="4.4" fill="#bc002d" />
    </>
  ),
  ko: (
    <>
      <path fill="#fff" d="M0 0h21v15H0z" />
      <g transform="rotate(33 10.5 7.5)">
        <circle cx="10.5" cy="7.5" r="3.6" fill="#0047a0" />
        <path fill="#cd2e3a" d="M6.9 7.5a3.6 3.6 0 0 1 7.2 0 1.8 1.8 0 0 1-3.6 0 1.8 1.8 0 0 0-3.6 0z" />
      </g>
      <path stroke="#000" strokeWidth=".6" d="m3 4.5 1.7-2.5M3.8 5l1.7-2.5M4.6 5.5 6.3 3M16.3 2 18 4.5M15.5 2.5 17.2 5M14.7 3l1.7 2.5M3 10.5 4.7 13M3.8 10l1.7 2.5M4.6 9.5 6.3 12M16.3 13l1.7-2.5M15.5 12.5l1.7-2.5M14.7 12l1.7-2.5" />
    </>
  ),
};

/** A language's flag beside its name, which says the language: the picture is decoration. */
export function LocaleFlag({ locale, className }: { locale: Locale; className?: string }) {
  return (
    <svg aria-hidden viewBox="0 0 21 15" className={cn("h-[15px] w-[21px] shrink-0 rounded-[3px] ring-1 ring-foreground/10", className)}>
      {FLAGS[locale]}
    </svg>
  );
}
