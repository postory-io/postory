/**
 * The zod schemas as react-hook-form actually consumes them.
 *
 * `auth.test.ts` proves the schemas reject the right input. That is not the same
 * claim as "the form shows the user an error", because between the two sits
 * `zodResolver`, which has to turn a `ZodIssue` into a `FieldError` filed under
 * the right field name. Two things break there and nowhere else:
 *
 *  - a `.superRefine` issue with no `path` (passwordSchema's) lands on the field
 *    the schema is nested under, or on nothing at all;
 *  - a cross-field `.refine({ path: [...] })` decides WHICH input turns red — get
 *    it wrong and "auth.validation.passwords_mismatch" appears under the field the user just
 *    typed correctly.
 *
 * Every auth form in `components/auth/*` is wired exactly this way.
 */
import { zodResolver } from "@hookform/resolvers/zod";
import { act, renderHook } from "@testing-library/react";
import { useForm, type Resolver } from "react-hook-form";
import { describe, expect, it, vi } from "vitest";

import {
  changePasswordSchema,
  registerSchema,
  resetPasswordSchema,
} from "@/lib/validations/auth";

type Fields = Record<string, string>;
type Errors = Record<string, { message?: string } | undefined>;
type Schema = Parameters<typeof zodResolver>[0];

/**
 * Every auth form declares its fields as strings, so erase the per-schema generic
 * rather than repeating this hook four times. The resolver under test is the real
 * one — only its declared input type is widened.
 */
const resolverFor = (schema: Schema) => zodResolver(schema) as unknown as Resolver<Fields>;

/**
 * `formState` is a Proxy that only tracks what was read during render, so the
 * hook body must touch `errors` or the re-render after submit never happens.
 */
function useValidatedForm(schema: Schema, defaultValues: Fields) {
  const form = useForm<Fields>({ resolver: resolverFor(schema), defaultValues });
  void form.formState.errors;
  return form;
}

async function submit(
  schema: Schema,
  values: Fields,
): Promise<{ errors: Errors; onValid: ReturnType<typeof vi.fn> }> {
  const onValid = vi.fn();
  const { result } = renderHook(() => useValidatedForm(schema, values));

  await act(async () => {
    await result.current.handleSubmit(onValid)();
  });

  return { errors: result.current.formState.errors as Errors, onValid };
}

describe("registerSchema through the resolver", () => {

  it("submits the typed values once both fields are acceptable", async () => {
    const { errors, onValid } = await submit(registerSchema, {
      email: "a@example.com",
      password: "Abcdefg1!",
    });

    expect(errors).toEqual({});
    expect(onValid).toHaveBeenCalledTimes(1);
    expect(onValid.mock.calls[0][0]).toMatchObject({
      email: "a@example.com",
      password: "Abcdefg1!",
    });
  });
});

describe("cross-field refinements pick the input that turns red", () => {
  it("blames the confirmation field, not the password the user just typed", async () => {
    const { errors, onValid } = await submit(resetPasswordSchema, {
      password: "Abcdefg1!",
      password_confirm: "Abcdefg1?",
    });

    expect(onValid).not.toHaveBeenCalled();
    expect(errors.password_confirm?.message).toBe("auth.validation.passwords_mismatch");
    expect(errors.password).toBeUndefined();
  });

  it("does the same on the change-password form, whose confirm field is named differently", async () => {
    const { errors, onValid } = await submit(changePasswordSchema, {
      current_password: "Whatever1!",
      new_password: "Abcdefg1!",
      new_password_confirm: "Abcdefg1?",
    });

    expect(onValid).not.toHaveBeenCalled();
    expect(errors.new_password_confirm?.message).toBe("auth.validation.passwords_mismatch");
    expect(errors.new_password).toBeUndefined();
    expect(errors.current_password).toBeUndefined();
  });
});
