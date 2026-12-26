/** What an act costs in credits, by its name in the code that asks. */
export interface CreditCosts {
  chat: number;
  /** Each chat model's own prices, the cheapest first. */
  chat_models?: { slug: string; name: string; message: number; post: number }[];
  post_assistant: number;
  publish: number;
  first_post?: number;
  more_post?: number;
  link?: number;
  web_search?: number;
}
