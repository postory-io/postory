/** A picked file that changed on the disk is said as that, never reported as our failure. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { fileChangedOr, FileChangedError } from "@/lib/fileChanged"
import { fileMd5 } from "@/lib/fileMd5"
import { presignedPut } from "@/lib/presignedPut"
import { isFinalRefusal } from "@/lib/uploadRefusal"
import { ApiError } from "@/services/api"
import { confirmFailure } from "@/services/media"
import { installFakeXhr, type XhrFake } from "@/test/fakes/xhr"

/** A pick as the browser leaves it once its file changed (`NotReadableError`) or went (`NotFoundError`). */
function stale(name = "NotReadableError"): File {
  const file = new File(["first part"], "clip.mp4", { type: "video/mp4" })
  const read = () => Promise.reject(new DOMException("could not be read", name))
  Object.defineProperty(file, "arrayBuffer", { value: read })
  Object.defineProperty(file, "slice", { value: () => Object.defineProperty(new Blob(["f"]), "arrayBuffer", { value: read }) })
  return file
}
const whole = () => new File(["a whole file"], "clip.mp4", { type: "video/mp4" })
const damaged = () => new ApiError(422, "damaged", { method: "POST", endpoint: "/confirm", body: { code: "unreadable_video" } })

let xhr: XhrFake
beforeEach(() => { xhr = installFakeXhr() })
afterEach(() => xhr.restore())

describe("a file that changed after the pick", () => {
  it.each(["NotReadableError", "NotFoundError"])("%s: the hash and the PUT say so, and nothing is reported", async (name) => {
    await expect(fileMd5(stale(name))).rejects.toBeInstanceOf(FileChangedError)
    const onError = vi.fn()
    const put = presignedPut({ url: "https://r2.test/x", body: stale(name), onError })
    xhr.last().fail()
    await expect(put).rejects.toBeInstanceOf(FileChangedError)
    expect(onError).not.toHaveBeenCalled()
  })

  it("a real network failure of an unchanged file is still reported with status 0", async () => {
    const onError = vi.fn()
    const put = presignedPut({ url: "https://r2.test/x", body: whole(), onError })
    xhr.last().fail()
    await expect(put).rejects.toThrow("Upload failed")
    expect(onError).toHaveBeenCalledWith(expect.any(Error), 0)
  })

  it("a refused confirm names the change; a damaged file that did not change stays damaged", async () => {
    const refused = damaged()
    expect(await confirmFailure(refused, stale())).toBeInstanceOf(FileChangedError)
    expect(await confirmFailure(refused, whole())).toBe(refused)
    const lost = new Error("offline")
    expect(await confirmFailure(lost, stale())).toBe(lost)
  })

  it("offers no retry, and any other read error stays itself", async () => {
    expect(isFinalRefusal(new FileChangedError())).toBe(true)
    const other = new Error("Upload failed")
    expect(await fileChangedOr(other, stale("SecurityError"))).toBe(other)
  })
})
