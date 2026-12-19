/**
 * Every data factory, one import.
 *
 *   import { makeUser, makeXConnector, calendarPostItem } from "@/test/factories";
 */
export * from "./user";
export * from "./connectors";
export * from "./posts";
export * from "./scheduling";
export * from "./calendar";
export * from "@/test/factories/billing";
export * from "./reference";
export * from "./misc";
export * from "./errors";
export * from "./backend";

// Namespaced, not star-exported: its short names (`usage`…) are generic.

// The wire-format helpers every fixture's timestamps go through. Re-exported
// here because a fixture that reaches for `Date#toISOString()` instead is the
// single most common way to fake a shape the backend never sends.
export { AT, AT_DATE, NOW, backendIso, backendIsoMicro, localDateKey } from "../support/time";
