/**
 * No regex lookbehind in shipped source: Safari < 16.4 cannot parse `(?<=` / `(?<!`
 * and loses the whole chunk. scripts/check-no-lookbehind.mjs finds one after a build; this catches it in the normal front tests.
 */
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs"
import { join, relative } from "node:path"

import { describe, expect, it } from "vitest"

const FRONT = join(__dirname, "..", "..", "..")
const TREES = ["src", "cloud"].map((tree) => join(FRONT, tree)).filter((dir) => existsSync(dir))

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return sources(path)
    return /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) ? [path] : []
  })
}

/** Lines holding a lookbehind outside a `//` or `/* … *\/` comment. */
function hits(text: string): number[] {
  const found: number[] = []
  let inBlock = false
  text.split("\n").forEach((raw, i) => {
    let line = raw
    if (inBlock) {
      const close = line.indexOf("*/")
      if (close === -1) return
      line = line.slice(close + 2)
      inBlock = false
    }
    line = line.replace(/\/\*.*?\*\//g, "")
    const open = line.indexOf("/*")
    if (open !== -1) {
      line = line.slice(0, open)
      inBlock = true
    }
    const trimmed = line.trimStart()
    if (trimmed.startsWith("//") || trimmed.startsWith("*")) return
    const code = line.replace(/(^|\s)\/\/.*$/, "")
    if (code.includes("(?<=") || code.includes("(?<!")) found.push(i + 1)
  })
  return found
}

describe("shipped source", () => {
  it("holds no regex lookbehind", () => {
    const found = TREES.flatMap(sources).flatMap((file) =>
      hits(readFileSync(file, "utf8")).map((line) => `${relative(FRONT, file)}:${line}`),
    )
    expect(found).toEqual([])
  })
})
