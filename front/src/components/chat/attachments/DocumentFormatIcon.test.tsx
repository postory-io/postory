/** A chat document's format icon: the format read from the file name. */
import { render } from "@testing-library/react"
import { describe, expect, it } from "vitest"
import { DocumentFormatIcon, documentFormat } from "./DocumentFormatIcon"

describe("documentFormat", () => {
  it.each([
    ["brief.PDF", "pdf"], ["plan.docx", "docx"], ["notes.md", "md"], ["notes.markdown", "md"],
    ["a.txt", "txt"], ["noext", "doc"], [null, "doc"],
  ])("%s → %s", (name, format) => expect(documentFormat(name)).toBe(format))

  it("labels the icon with its format", () => {
    const { container } = render(<DocumentFormatIcon name="plan.docx" />)
    expect(container.querySelector("svg")).toHaveAttribute("data-format", "docx")
    expect(container.textContent).toBe("DOCX")
  })
})
