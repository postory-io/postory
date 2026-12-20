import { expect, it } from "vitest"
import { pastedPostLink } from "./postLink"

const here = "https://postory.io"
it.each([
  [`${here}/calendar?focus=abc`, true],
  [`  ${here}/calendar?view=list&focus=abc \n`, true],
  [`${here}/p/token-1`, true],
  ["https://evil.example/calendar?focus=abc", false],
  [`${here}/calendar`, false],
  ["just words", false],
])("%s names a post: %s", (text, yes) => {
  expect(pastedPostLink(text, here) !== null).toBe(yes)
})
