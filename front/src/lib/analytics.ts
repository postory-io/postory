/**
 * The product analytics client. This edition sends nothing anywhere; the calls stay, so an edition that
 * measures puts its own client here.
 */
type Properties = Record<string, unknown>;

const analytics = {
  __loaded: false,
  capture(_event: string, _properties?: Properties | null, _options?: Properties): void {},
  captureException(_error: unknown, _properties?: Properties): void {},
  identify(_id?: string, _set?: Properties, _setOnce?: Properties): void {},
  register(_properties: Properties): void {},
  reset(): void {},
  /** Undefined: no flag is set, so each caller takes the way it has without one. */
  isFeatureEnabled(_flag: string): boolean | undefined {
    return undefined;
  },
  get_distinct_id(): string | undefined {
    return undefined;
  },
  get_session_id(): string | undefined {
    return undefined;
  },
};

export default analytics;
