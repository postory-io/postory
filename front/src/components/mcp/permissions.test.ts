/**
 * The prerequisite rules the two permission UIs share.
 *
 * `nextGrantScopes` is what Settings → MCP sends on a PATCH, `consentScopes`
 * what the consent page keeps ticked, so the auto-untick is pinned here once
 * rather than re-derived in each UI's render test. The backend applies the same
 * rule to whatever arrives (`scopes.drop_unmet`, and `_legacy_unmet` for the
 * carve-out below), so a drift here is a UI that flickers, never a grant that
 * widens.
 */
import { describe, expect, it } from "vitest";

import {
  MCP_PERMISSIONS,
  consentScopes,
  dependentsOf,
  dropUnmetScopes,
  nextGrantScopes,
} from "./permissions";

const READ = "postory:read";
const DRAFTS = "postory:drafts";
const PUBLISH = "postory:publish";
const DATA = "postory:data";
const IMPORT = "postory:import";
const ALL = [READ, DRAFTS, PUBLISH, DATA, IMPORT];

describe("MCP permission rows", () => {
  it("lists four rows, with import last and needing account data", () => {
    expect(MCP_PERMISSIONS.map((row) => row.scope)).toEqual([
      DRAFTS,
      PUBLISH,
      DATA,
      IMPORT,
    ]);
    expect(dependentsOf(DATA).map((row) => row.scope)).toEqual([IMPORT]);
  });

  it("carries the English text for every id it hands a UI", () => {
    // The ids are data, so no call site has a literal `defaultMessage` the
    // catalogue test can read (`locales/callSites.test.ts`).
    for (const row of MCP_PERMISSIONS) {
      expect(row.label.length).toBeGreaterThan(0);
      expect(row.hint.length).toBeGreaterThan(0);
      if (row.requiresNoteId) expect(row.requiresNote).toBeTruthy();
      if (row.requiresConsentNoteId) expect(row.requiresConsentNote).toBeTruthy();
      if (row.keyNoteId) expect(row.keyNote).toBeTruthy();
    }
  });

  it("says only on the key card that a key may disconnect an account", () => {
    // The consent page and the Connected apps card show `hint`; only
    // ApiKeyCreateCard adds `keyNote`. No AI app disconnects.
    const publish = MCP_PERMISSIONS.find((row) => row.scope === PUBLISH)!;
    expect(publish.keyNote).toMatch(/disconnects an account/);
    for (const row of MCP_PERMISSIONS) expect(row.hint).not.toMatch(/disconnect/i);
  });

  it("unticking account data unticks getting account data", () => {
    expect(nextGrantScopes(ALL, DATA, false)).toEqual([READ, DRAFTS, PUBLISH]);
  });

  it("ticking account data does not tick import back on", () => {
    expect(nextGrantScopes([READ, DRAFTS], DATA, true)).toEqual([
      READ,
      DRAFTS,
      DATA,
    ]);
  });

  it("keeps a scope it does not model, and a HELD one whose requirement is always-on", () => {
    // `postory:read` has no row of its own. Publish on a grant made before
    // drafts became always-on must survive too: dropping it would cancel the
    // deliveries that grant has already queued (`_legacy_unmet`).
    expect(dropUnmetScopes([READ, PUBLISH, DATA], [READ, PUBLISH, DATA])).toEqual([
      READ,
      PUBLISH,
      DATA,
    ]);
    expect(nextGrantScopes([READ, PUBLISH, DATA], DATA, false)).toEqual([
      READ,
      PUBLISH,
    ]);
  });

  it("drops publish when drafts is missing and publish is NOT already held", () => {
    // The carve-out is for what a legacy grant already has, never for turning
    // a permission ON that the server would refuse — same as `_legacy_unmet`,
    // which checks `scope in before`.
    expect(dropUnmetScopes([READ, PUBLISH, DATA], [READ, DATA])).toEqual([
      READ,
      DATA,
    ]);
    expect(dropUnmetScopes([READ, PUBLISH, DATA])).toEqual([READ, DATA]);
    expect(nextGrantScopes([READ, DATA], PUBLISH, true)).toEqual([READ, DATA]);
  });

  it("drops an unmet row wherever it sits in the list", () => {
    expect(dropUnmetScopes([IMPORT, READ, DRAFTS], [IMPORT, READ, DRAFTS])).toEqual([
      READ,
      DRAFTS,
    ]);
    expect(dropUnmetScopes(ALL, ALL)).toEqual(ALL);
  });

  it("counts the always-on rows as present at consent", () => {
    // Drafts is granted whatever the consent page sends, so publish is not
    // dropped there — the backend runs `drop_unmet` over the set that includes
    // it. Only optional scopes come back: the body carries nothing else.
    expect(consentScopes([PUBLISH, DATA, IMPORT])).toEqual([
      PUBLISH,
      DATA,
      IMPORT,
    ]);
    expect(consentScopes([PUBLISH, IMPORT])).toEqual([PUBLISH]);
  });
});
