/**
 * How a network's media limits read to people, in the user's locale: a byte cap
 * in whole binary MB rounded down ("286 MB"), or GB to one decimal at most
 * ("4 GB", "1.5 GB"); a duration in its largest whole unit ("90 sec", "5 min",
 * "4 hr"; uk "…", "…", "…"). The backend's `networks/base.size_label`
 * rounds the same way, so the card, the composer and the server name one number.
 */
import type { IntlShape } from "react-intl"

const MB = 1024 * 1024
const GB = 1024 * MB

type NumberIntl = Pick<IntlShape, "formatNumber">

/** Bytes as whole MB, rounded down: what a limit message names. */
export function wholeMb(bytes: number): number {
  return Math.floor(bytes / MB)
}

export function mediaSizeLabel(intl: NumberIntl, bytes: number): string {
  const gigabytes = bytes >= GB
  const value = gigabytes ? Math.floor((bytes * 10) / GB) / 10 : wholeMb(bytes)
  return intl.formatNumber(value, {
    style: "unit", unit: gigabytes ? "gigabyte" : "megabyte", unitDisplay: "short", maximumFractionDigits: 1,
  })
}

export function durationLabel(intl: NumberIntl, seconds: number): string {
  const [unit, size] = seconds >= 3600 && seconds % 3600 === 0 ? ["hour", 3600]
    : seconds >= 60 && seconds % 60 === 0 ? ["minute", 60] : ["second", 1]
  return intl.formatNumber(seconds / size, { style: "unit", unit, unitDisplay: "short" })
}
