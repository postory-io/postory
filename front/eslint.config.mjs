import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

const NO_NATIVE_SELECT = {
  selector: "JSXOpeningElement[name.name='select']",
  message:
    "No native <select>: use Select from @/components/ui/select (a choice) or DropdownMenu from @/components/ui/dropdown-menu (an action menu).",
};

// The browser's grey title bubble is not our tooltip ("…"):
// a hint is Hint/Tooltip from @/components/ui/tooltip.
// An <iframe>'s title is its accessible name, not a hint. The second selector
// catches the components that pass `title` through to their DOM element.
const NO_NATIVE_TITLE_MESSAGE =
  "No native title tooltips: use @/components/ui/tooltip.";
const NO_NATIVE_TITLE = [
  {
    selector:
      "JSXOpeningElement[name.name=/^[a-z]/]:not([name.name='iframe']) > JSXAttribute[name.name='title']",
    message: NO_NATIVE_TITLE_MESSAGE,
  },
  {
    selector:
      "JSXOpeningElement[name.name=/^(Button|Badge|Link|Input|Textarea|Label)$|Trigger$/] > JSXAttribute[name.name='title']",
    message: NO_NATIVE_TITLE_MESSAGE,
  },
];

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  {
    rules: {
      // A react-icons pack is one generated file of thousands of icons; importing one
      // icon makes Turbopack compile the whole pack (client + SSR) and OOMs next dev.
      "no-restricted-imports": [
        "error",
        {
          // Every lucide export of a sparkle glyph, its aliases included (Wand2 and Stars
          // are WandSparkles and Sparkles under other names).
          paths: [
            {
              name: "lucide-react",
              importNames: [
                "Sparkles",
                "Sparkle",
                "SparklesIcon",
                "SparkleIcon",
                "LucideSparkles",
                "LucideSparkle",
                "WandSparkles",
                "WandSparklesIcon",
                "LucideWandSparkles",
                "Wand2",
                "Wand2Icon",
                "LucideWand2",
                "Stars",
                "StarsIcon",
                "LucideStars",
                "PencilSparkles",
                "PencilSparklesIcon",
                "LucidePencilSparkles",
                "BroomSparkles",
                "BroomSparklesIcon",
                "LucideBroomSparkles",
                "MopSparkles",
                "MopSparklesIcon",
                "LucideMopSparkles",
              ],
              message:
                "Sparkle/star 'AI' icons are banned in Postory. Use PiPenNibStraightLight (AI Post Studio's icon) for AI writing, or GiBrain for AI analysis.",
            },
          ],
          patterns: [
            {
              group: ["react-icons/*", "!react-icons/lib"],
              message:
                "Import icons from @/components/ui/reactIconsSubset (add the icon there, see its header), never a react-icons pack.",
            },
          ],
        },
      ],
    },
  },
  {
    // The app is App Router only: this rule looks for a pages/ directory and flags every
    // internal <a> once per folder it guesses is one.
    // The React Compiler checks (react-hooks 6) are advice for code the compiler would
    // optimise, not bugs: they warn, so `npm run lint` is a gate a contributor can pass.
    rules: {
      "@next/next/no-html-link-for-pages": "off",
      "react-hooks/set-state-in-effect": "warn",
      "react-hooks/refs": "warn",
      "react-hooks/preserve-manual-memoization": "warn",
    },
  },
  {
    // One look for every menu ("Everything must be unified"): a bare
    // <select> opens the browser's own menu. Admin pages are staff tools.
    files: ["{src,cloud}/**/*.{ts,tsx}"],
    ignores: ["src/components/ui/**", "src/app/[[]lang[]]/*cloud*/admin/**", "cloud/components/admin/**"],
    rules: {
      "no-restricted-syntax": ["error", NO_NATIVE_SELECT, ...NO_NATIVE_TITLE],
    },
  },
  {
    // The title guard reaches the primitives and admin too (one block per file:
    // a later no-restricted-syntax replaces an earlier one, never merges).
    files: ["src/components/ui/**/*.{ts,tsx}", "src/app/[[]lang[]]/*cloud*/admin/**/*.{ts,tsx}", "cloud/components/admin/**/*.{ts,tsx}"],
    rules: {
      "no-restricted-syntax": ["error", ...NO_NATIVE_TITLE],
    },
  },
  // Override default ignores of eslint-config-next.
  globalIgnores([
    // Default ignores of eslint-config-next:
    ".next/**",
    "out/**",
    "build/**",
    "next-env.d.ts",
  ]),
]);

export default eslintConfig;
