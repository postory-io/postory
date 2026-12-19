// @ts-check
/**
 * Right-to-left for the whole site and app (Arabic, Hebrew), made from the CSS as it is
 * written for left-to-right: a PostCSS plugin, run after Tailwind's, that turns every
 * left/right into start/end (`margin-left` → `margin-inline-start`, `pl-4`, `left-0`,
 * `text-left`, `rounded-l` …). In a left-to-right page each means what it did; under
 * `<html dir="rtl">` the layout turns by itself, with no second set of styles.
 *
 * So `ml-2` and `margin-left` go on being written as usual. What it leaves alone:
 *   - a position in per cent (`left: 50%`): it comes with a translate, which has no start;
 *   - inline `style={{ left }}`, set from measured coordinates.
 * A translate, a slide-in or anything else that moves sideways says its other way itself:
 * `rtl:-translate-x-full`. A part that must not turn (code, a chart, a drawing of another
 * product) carries `dir="ltr"`.
 */

/** @type {Record<string, string>} */
const PROPERTIES = {
  left: "inset-inline-start",
  right: "inset-inline-end",
  "border-top-left-radius": "border-start-start-radius",
  "border-top-right-radius": "border-start-end-radius",
  "border-bottom-left-radius": "border-end-start-radius",
  "border-bottom-right-radius": "border-end-end-radius",
};
for (const [side, logical] of [["left", "inline-start"], ["right", "inline-end"]]) {
  for (const box of ["margin", "padding", "scroll-margin", "scroll-padding"]) PROPERTIES[`${box}-${side}`] = `${box}-${logical}`;
  for (const part of ["", "-width", "-style", "-color"]) PROPERTIES[`border-${side}${part}`] = `border-${logical}${part}`;
}
/** @type {Record<string, Record<string, string>>} */
const VALUES = {
  "text-align": { left: "start", right: "end" },
  float: { left: "inline-start", right: "inline-end" },
  clear: { left: "inline-start", right: "inline-end" },
};
/** Four-sided shorthands whose left and right differ: the sides they set, in the shorthand's order. */
const SIDES = {
  margin: ["margin-top", "margin-inline-end", "margin-bottom", "margin-inline-start"],
  padding: ["padding-top", "padding-inline-end", "padding-bottom", "padding-inline-start"],
  inset: ["top", "inset-inline-end", "bottom", "inset-inline-start"],
};
const CORNERS = ["border-start-start-radius", "border-start-end-radius", "border-end-end-radius", "border-end-start-radius"];

/** `0 calc(1px + 2px) 0` as its values: a space inside brackets separates nothing. @param {string} value */
const parts = (value) => value.trim().match(/(?:[^\s(]|\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\))+/g) ?? [];
/** @param {string} value */
const isPercentPosition = (value) => /\d%/.test(value) && !/^-?100%$/.test(value.trim());

/** @returns {import("postcss").Plugin} */
export default function cssLogical() {
  return {
    postcssPlugin: "css-logical",
    // `Once`, after Tailwind's own `Once`, so its utilities are in the sheet.
    Once(root) {
      root.walkDecls((decl) => {
        const prop = decl.prop.toLowerCase();
        if ((prop === "left" || prop === "right") && isPercentPosition(decl.value)) return;
        if (PROPERTIES[prop]) decl.prop = PROPERTIES[prop];
        else if (VALUES[prop]?.[decl.value]) decl.value = VALUES[prop][decl.value];
        else if (prop in SIDES || prop === "border-radius") {
          const values = parts(decl.value);
          const corners = prop === "border-radius";
          if (decl.value.includes("/") && !decl.value.includes("calc(")) return;
          const [a, b, c = a, d = b] = values;
          if (values.length < 2 || (corners ? a === b && c === d : b === d)) return;
          const names = corners ? CORNERS : SIDES[/** @type {keyof typeof SIDES} */ (prop)];
          [a, b, c, d].forEach((value, i) => decl.cloneBefore({ prop: names[i], value }));
          decl.remove();
        }
      });
    },
  };
}
cssLogical.postcss = true;
