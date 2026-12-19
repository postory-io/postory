import cssLogical from "./scripts/css-logical.mjs";
import tailwindPublicSources from "./scripts/tailwind-public-sources.mjs";

// The plugin gives globals.css its Tailwind @source lines; it must
// run before Tailwind's. An object, not a string: Turbopack bundles this config
// and require()s a string from its own build directory. Tailwind's stays a
// string: bundled, its native modules fail the build. Vite (the tests) rejects
// the mix and reads no PostCSS config (vitest.config.mts).
const config = {
  // cssLogical after Tailwind's: it turns left/right into start/end for the right-to-left languages.
  plugins: [tailwindPublicSources(), "@tailwindcss/postcss", cssLogical()],
};

export default config;
