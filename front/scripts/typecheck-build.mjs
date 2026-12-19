// The type check `next build` runs, as its own step: front/Dockerfile.prod runs
// `next typegen` then this, and `next build` after it with
// POSTORY_TYPECHECKED=1 (next.config.ts then skips Next's own pass).
//
// Why a separate step: inside the bounded prod builder
// Next's "Running TypeScript" phase was the build's memory peak — 4427 MiB anon
// of the 6144 MiB cap — because Next's type-check worker runs while the build
// process still holds its compile. On its own the checker holds only its own
// program.
//
// Same semantics as next/dist/lib/typescript/runTypeCheck.js (16.2.12): the
// project tsconfig, `.next/dev/types` left out, and diagnostics in test files
// (`*.test.*`, `*.spec.*`, `__tests__/`, `__mocks__/`) and the helpers they share (`src/test/`) ignored — they carry a
// standing baseline that `next build` never failed on, so a plain `tsc --noEmit`
// would refuse every build. Unlike Next it prints every error, not the first.
// Fails closed: no tsconfig inputs, or no generated route types (typegen did
// not run, so page/route export validation would silently be skipped), is a
// failure, never a pass.
import path from "node:path";
import ts from "typescript";

const dir = process.cwd();
const tsconfig = path.join(dir, "tsconfig.json");
const host = {
  getCanonicalFileName: (f) => f,
  getCurrentDirectory: () => dir,
  getNewLine: () => "\n",
};
const die = (msg) => {
  console.error(`typecheck: FAILED — ${msg}`);
  process.exit(1);
};

const { config, error } = ts.readConfigFile(tsconfig, ts.sys.readFile);
if (error) die(ts.formatDiagnostic(error, host));
const parsed = ts.parseJsonConfigFileContent(config, ts.sys, dir);
const configErrors = parsed.errors.filter((d) => d.code !== 18003);
if (configErrors.length) die(ts.formatDiagnostics(configErrors, host));

const devTypes = path.join(dir, ".next", "dev", "types");
const typesDir = path.join(dir, ".next", "types") + path.sep;
const fileNames = parsed.fileNames.filter((f) => !f.startsWith(devTypes));
if (fileNames.length === 0) die(`no input files from ${tsconfig}`);
if (!fileNames.some((f) => f.startsWith(typesDir)))
  die("no .next/types/* input: run `npx next typegen` first");

// TYPECHECK_BUILD_INFO names a .tsbuildinfo kept between builds (Dockerfile.prod:
// a cache mount): only files that changed, and those their change reaches, are
// checked again. Cold on the 2-CPU builder it took 186 s of every front deploy.
// Unset, or the file gone: one cold pass.
const { incremental: _i, tsBuildInfoFile: _t, composite: _c, ...base } =
  parsed.options;
const buildInfo = process.env.TYPECHECK_BUILD_INFO;
const options = {
  ...base,
  declarationMap: false,
  emitDeclarationOnly: false,
  noEmit: true,
  ...(buildInfo ? { incremental: true, tsBuildInfoFile: buildInfo } : {}),
};
const builder = buildInfo
  ? ts.createIncrementalProgram({ rootNames: fileNames, options })
  : undefined;
const program = builder?.getProgram() ?? ts.createProgram(fileNames, options);
const ignoredFile =
  /[\\/]__(?:tests|mocks)__[\\/]|[\\/]src[\\/]test[\\/]|(?<=[\\/.])(?:spec|test)\.[^\\/]+$/;
// Through the builder, an unchanged file's diagnostics come from the last run.
const all = ts.getPreEmitDiagnostics(builder ?? program);
// noEmit: writes the .tsbuildinfo alone, errors or not.
builder?.emit();
const kept = all.filter((d) => !(d.file && ignoredFile.test(d.file.fileName)));
const errors = kept.filter((d) => d.category === ts.DiagnosticCategory.Error);

const summary = `${fileNames.length} input files, ${program.getSourceFiles().length} in program, ${all.length - kept.length} test-file diagnostic(s) ignored as next build ignores them`;
if (errors.length) {
  console.error(ts.formatDiagnosticsWithColorAndContext(errors, host));
  die(`${errors.length} type error(s); ${summary}`);
}
console.log(`typecheck: CLEAN — ${summary}`);
