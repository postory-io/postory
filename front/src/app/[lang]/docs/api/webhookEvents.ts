/**
 * Each webhook event's `data` fields, read from the contract's OpenAPI
 * `webhooks` section (`back/app/services/webhooks/payloads.py` is their one
 * home). Pure: the webhooks page reads it on the server.
 */
import openapiJson from "@/content/api/openapi.v1.json";

import { typeOf, type Schema } from "./apiDocs";

type WebhookDoc = {
  webhooks?: Record<string, { post?: { requestBody?: { content?: Record<string, { schema?: Schema }> } } }>;
  components: { schemas: Record<string, Schema> };
};

export type WebhookField = { name: string; type: string; required: boolean };
export type WebhookEventDoc = { name: string; fields: WebhookField[] };

const ref = (schema: Schema | undefined, doc: WebhookDoc): Schema | undefined =>
  schema?.$ref ? doc.components.schemas[schema.$ref.split("/").pop() ?? ""] : schema;

/** The object a field holds — a `$ref`, or one `$ref` beside null — or undefined for a scalar. */
const nestedObject = (schema: Schema, doc: WebhookDoc): Schema | undefined => {
  const refs = schema.anyOf ? schema.anyOf.filter((s) => s.type !== "null") : [schema];
  const target = refs.length === 1 ? ref(refs[0], doc) : undefined;
  return target?.properties ? target : undefined;
};

/** `schema`'s fields, and one level of each nested object's (`account.handle`). */
function fieldsOf(schema: Schema | undefined, doc: WebhookDoc, prefix = "", depth = 0): WebhookField[] {
  const required = new Set(schema?.required ?? []);
  return Object.entries(schema?.properties ?? {}).flatMap(([field, child]) => {
    const row = { name: `${prefix}${field}`, type: typeOf(child), required: required.has(field) };
    const nested = depth === 0 ? nestedObject(child, doc) : undefined;
    return nested ? [row, ...fieldsOf(nested, doc, `${row.name}.`, depth + 1)] : [row];
  });
}

export function webhookEvents(doc: WebhookDoc = openapiJson as unknown as WebhookDoc): WebhookEventDoc[] {
  return Object.entries(doc.webhooks ?? {}).map(([name, item]) => {
    const envelope = ref(item.post?.requestBody?.content?.["application/json"]?.schema, doc);
    return { name, fields: fieldsOf(ref(envelope?.properties?.data, doc), doc) };
  });
}
