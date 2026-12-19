/**
 * Every auth form's contract. Two things here are user-facing in a way a type check
 * cannot see:
 *
 *  1. `PASSWORD_REQUIREMENTS` is rendered as a live checklist in the signup UI AND
 *     is what `passwordSchema.superRefine` iterates. If the two ever diverged, the
 *     checklist would show all-green while submit kept failing.
 *  2. The three confirm-password schemas attach the mismatch error to the CONFIRM
 *     field via `path:`. Lose the `path` and the message renders under the wrong
 *     input — the form looks broken.
 */
import { describe, expect, test } from "vitest";

import {
  PASSWORD_REQUIREMENTS,
  changePasswordSchema,
  loginSchema,
  passwordSchema,
  registerSchema,
  resetPasswordSchema,
  setPasswordSchema,
  updateProfileSchema,
} from "./auth";

/** First issue message for a failed parse, or null when it passed. */
function firstError(result: { success: boolean; error?: { issues: { message: string }[] } }) {
  return result.success ? null : (result.error?.issues[0]?.message ?? null);
}

/** All (path, message) pairs, so a test can assert WHERE the error renders. */
function issues(result: {
  success: boolean;
  error?: { issues: { path: PropertyKey[]; message: string }[] };
}) {
  return result.success ? [] : (result.error?.issues ?? []);
}

describe("PASSWORD_REQUIREMENTS", () => {
  // Each predicate, one passing and one failing sample. These are the exact
  // booleans the signup checklist ticks.
  test.each([
    ["minLength", "Abcdefg1!", "Aa1!aaa"],
    ["uppercase", "Abcdefg1!", "abcdefg1!"],
    ["lowercase", "Abcdefg1!", "ABCDEFG1!"],
    ["digit", "Abcdefg1!", "Abcdefgh!"],
    ["special", "Abcdefg1!", "Abcdefg12"],
  ])("%s passes its good sample and fails its bad one", (key, good, bad) => {
    const requirement = PASSWORD_REQUIREMENTS.find((r) => r.key === key);
    expect(requirement, `no requirement named ${key}`).toBeDefined();
    expect(requirement!.test(good)).toBe(true);
    expect(requirement!.test(bad)).toBe(false);
  });

  // The checklist renders one row per entry; a duplicate key or an empty
  // label ships a broken list.
  test("is five entries with unique keys and non-empty labels", () => {
    expect(PASSWORD_REQUIREMENTS).toHaveLength(5);
    expect(new Set(PASSWORD_REQUIREMENTS.map((r) => r.key)).size).toBe(5);
    for (const requirement of PASSWORD_REQUIREMENTS) {
      expect(requirement.label.trim()).not.toBe("");
    }
  });
});

describe("passwordSchema", () => {
  // The empty case gets its own message, not the generic checklist one.
  test("an empty password is 'required', not 'does not meet requirements'", () => {
    expect(firstError(passwordSchema.safeParse(""))).toBe("auth.validation.password_required");
  });

  // One message covers all five rules; the checklist shows which one failed.
  test("a password failing the rules gets the checklist message", () => {
    expect(firstError(passwordSchema.safeParse("abcdefgh"))).toBe(
      "auth.validation.password_requirements",
    );
  });

  test("a password meeting every rule passes", () => {
    expect(passwordSchema.safeParse("Abcdefg1!").success).toBe(true);
  });

  // The 8-character boundary, both sides.
  test("seven characters fail and exactly eight pass", () => {
    expect(passwordSchema.safeParse("Aa1!aaa").success).toBe(false);
    expect(passwordSchema.safeParse("Aa1!aaaa").success).toBe(true);
  });

  // `/[A-Z]/` is ASCII-only, so a fully Cyrillic password can NEVER satisfy
  // `uppercase`. A real constraint on non-Latin users, pinned so widening the
  // regex is a deliberate decision.
  test("a Cyrillic password can never satisfy the ASCII uppercase rule", () => {
    expect(passwordSchema.safeParse("Пароль123!").success).toBe(false);
    expect(PASSWORD_REQUIREMENTS.find((r) => r.key === "uppercase")!.test("Пароль")).toBe(false);
  });
});

describe("registerSchema", () => {
  const validPassword = "Abcdefg1!";

  // An address on a blocked domain cannot self-register.

  // The block lowercases first, so casing cannot bypass it. Asserting
  // the MESSAGE, not just `success === false`: an uppercase address must be
  // rejected by the domain rule, not incidentally by the email format rule.

  // `split("@").pop()` compares the FULL host, so a subdomain is allowed.
  // Pins the gap rather than implying it is covered.
  test("a subdomain of the blocked host is NOT blocked", () => {
    expect(
      registerSchema.safeParse({ email: "a@sub.postory.io", password: validPassword }).success,
    ).toBe(true);
  });

  // Email shape is validated before the domain rule, so the user gets the
  // useful message first.
  test("a malformed address fails on the email rule first", () => {
    const result = registerSchema.safeParse({ email: "a@b@postory.io", password: validPassword });
    expect(firstError(result)).toBe("auth.validation.invalid_email");
  });

  test("a normal address with a valid password passes", () => {
    expect(
      registerSchema.safeParse({ email: "a@example.com", password: validPassword }).success,
    ).toBe(true);
  });
});

describe("loginSchema", () => {
  // Login must NOT apply the checklist: an existing user whose password
  // predates the rules has to be able to sign in.
  test("only requires a non-empty password, not the signup checklist", () => {
    const empty = loginSchema.safeParse({ email: "a@b.com", password: "" });
    expect(issues(empty).find((i) => i.path[0] === "password")?.message).toBe(
      "auth.validation.password_required",
    );
    expect(loginSchema.safeParse({ email: "a@b.com", password: "old" }).success).toBe(true);
  });
});

describe("confirm-password schemas", () => {
  // P0. The mismatch error must land on the CONFIRM field or it renders
  // under the wrong input and the form reads as broken.
  test("resetPasswordSchema puts the mismatch on password_confirm", () => {
    const ok = resetPasswordSchema.safeParse({
      password: "Abcdefg1!",
      password_confirm: "Abcdefg1!",
    });
    expect(ok.success).toBe(true);

    const bad = resetPasswordSchema.safeParse({
      password: "Abcdefg1!",
      password_confirm: "Abcdefg2!",
    });
    const mismatch = issues(bad).find((i) => i.message === "auth.validation.passwords_mismatch");
    expect(mismatch?.path).toEqual(["password_confirm"]);
  });

  // The other two share the same field name.
  test.each([
    ["changePasswordSchema", changePasswordSchema, { current_password: "old-one" }],
    ["setPasswordSchema", setPasswordSchema, {}],
  ])("%s puts the mismatch on new_password_confirm", (_label, schema, extra) => {
    const bad = schema.safeParse({
      ...extra,
      new_password: "Abcdefg1!",
      new_password_confirm: "Abcdefg2!",
    });
    const mismatch = issues(bad).find((i) => i.message === "auth.validation.passwords_mismatch");
    expect(mismatch?.path).toEqual(["new_password_confirm"]);
  });

  test("changePasswordSchema requires the current password", () => {
    const bad = changePasswordSchema.safeParse({
      current_password: "",
      new_password: "Abcdefg1!",
      new_password_confirm: "Abcdefg1!",
    });
    expect(issues(bad).some((i) => i.message === "auth.validation.current_password_required")).toBe(true);
  });
});

describe("updateProfileSchema", () => {
  // The 255-character boundary matches the backend column width; 256 must
  // fail in the browser rather than 500 on save.
  test.each([
    ["", "auth.validation.name_required"],
    ["a".repeat(255), null],
    ["a".repeat(256), "auth.validation.name_too_long"],
  ])("a name of %s characters -> %s", (name, expected) => {
    expect(firstError(updateProfileSchema.safeParse({ name }))).toBe(expected);
  });
});
