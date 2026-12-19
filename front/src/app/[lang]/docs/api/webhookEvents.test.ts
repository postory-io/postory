/** `/docs/api/webhooks` reads each event's fields from the contract, one level
 *  into nested objects (an account, a delivery, a reply's author). */
import { describe, expect, it } from "vitest";

import { webhookEvents } from "./webhookEvents";

const fieldsOf = (name: string) => {
  const event = webhookEvents().find((e) => e.name === name);
  if (!event) throw new Error(`no ${name} in the contract`);
  return Object.fromEntries(event.fields.map((f) => [f.name, f]));
};

describe("webhookEvents", () => {
  it("lists a nested object's fields under its own row", () => {
    const fields = fieldsOf("post.published");
    expect(fields.account).toMatchObject({ type: "WebhookAccount", required: true });
    expect(fields["account.handle"]).toMatchObject({ type: "string", required: false });
    expect(fields["account.platform"]).toMatchObject({ type: "string", required: true });
    expect(fields["account.connection_id"]).toMatchObject({ type: "string", required: true });
    expect(fields["delivery.id"]).toMatchObject({ type: "string", required: true });
    expect(fields["delivery.kind"]).toMatchObject({ type: '"scheduled" | "now"', required: true });
  });

  it("expands a reply's author and keeps scalar fields flat", () => {
    const fields = fieldsOf("reply.received");
    expect(fields["author.username"]).toMatchObject({ type: "string", required: false });
    expect(fields["author.display_name"]).toMatchObject({ type: "string", required: false });
    expect(fields.reply_id).toMatchObject({ type: "string", required: true });
    expect(Object.keys(fields).some((name) => name.startsWith("reply_id."))).toBe(false);
  });

  it("expands an object held beside null and goes only one level deep", () => {
    const doc = {
      webhooks: { "x.event": { post: { requestBody: { content: { "application/json": { schema: { $ref: "#/components/schemas/Env" } } } } } } },
      components: {
        schemas: {
          Env: { properties: { data: { $ref: "#/components/schemas/Data" } } },
          Data: { properties: { outer: { anyOf: [{ $ref: "#/components/schemas/Outer" }, { type: "null" }] } } },
          Outer: { properties: { inner: { $ref: "#/components/schemas/Inner" } }, required: ["inner"] },
          Inner: { properties: { deep: { type: "string" } } },
        },
      },
    };
    expect(webhookEvents(doc)[0].fields.map((f) => f.name)).toEqual(["outer", "outer.inner"]);
  });
});
