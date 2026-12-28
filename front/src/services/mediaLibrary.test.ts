/** Library uploads hash first (a known file sends no bytes) and folder rename / delete over the wire. */
import { createHash } from "node:crypto"
import { http, HttpResponse } from "msw"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { installFakeXhr } from "@/test/fakes/xhr"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"

const processed = vi.hoisted(() => ({ fn: vi.fn(async (file: File) => file) }))
vi.mock("@/lib/imageProcessing", () => ({ processImage: processed.fn }))

import { deleteLibraryFolder, renameLibraryFolder, uploadLibraryFile } from "./mediaLibrary"

vi.setConfig({ testTimeout: 20_000 })

const KEPT = "a55e7000-0000-4000-8000-000000000001"
const NEW = "a55e7000-0000-4000-8000-000000000002"
const FOLDER = "f01de700-0000-4000-8000-000000000003"

const md5 = (text: string) => createHash("md5").update(text).digest("hex")
const asset = (id: string, duplicate: boolean) => ({
  id, url: `https://cdn.test/u/library/${id}.jpg`, media_type: "image", mime_type: "image/jpeg", file_size: 11,
  file_name: "sunrise.jpg", created_at: "2026-11-20T10:00:00Z", used_in_posts: 0, duplicate,
})

let xhr: ReturnType<typeof installFakeXhr> | null = null
beforeEach(() => { processed.fn.mockImplementation(async (file: File) => file) })
afterEach(() => { xhr?.restore(); xhr = null })

describe("uploadLibraryFile", () => {
  it("sends the file's MD5 first; a file already in the library answers as that file and nothing is PUT", async () => {
    const requests = captureRequests()
    server.use(http.post(api("/api/media-library/upload"), () => HttpResponse.json({
      asset_id: KEPT, upload_url: null, duplicate: true, asset: asset(KEPT, true),
    })))
    xhr = installFakeXhr()

    const result = await uploadLibraryFile(new File(["same photo!"], "sunrise.jpg", { type: "image/jpeg" }), undefined, FOLDER)

    expect(result).toMatchObject({ id: KEPT, duplicate: true })
    expect(xhr.requests).toHaveLength(0)
    const seen = await requests.matching("/media-library")
    expect(seen.map((r) => `${r.method} ${r.path}`)).toEqual(["POST /api/media-library/upload"])
    expect(seen[0].jsonBody).toEqual({
      file_name: "sunrise.jpg", mime_type: "image/jpeg", file_size: 11, folder_id: FOLDER, content_md5: md5("same photo!"),
    })
  })

  it("a new file is PUT and confirmed as before; a downsized image also names the picked file", async () => {
    const requests = captureRequests()
    server.use(
      http.post(api("/api/media-library/upload"), () => HttpResponse.json({
        asset_id: NEW, upload_url: "https://r2.test/put/new", duplicate: false, asset: null,
      })),
      http.post(api(`/api/media-library/${NEW}/confirm`), () => HttpResponse.json(asset(NEW, false))),
    )
    processed.fn.mockImplementation(async (file: File) => new File(["small"], file.name, { type: file.type }))
    xhr = installFakeXhr()

    const pending = uploadLibraryFile(new File(["a big original"], "sunrise.jpg", { type: "image/jpeg" }))
    await vi.waitFor(() => expect(xhr!.requests).toHaveLength(1))
    xhr.last().succeed(200)

    await expect(pending).resolves.toMatchObject({ id: NEW, duplicate: false })
    expect(xhr.last()).toMatchObject({ method: "PUT", url: "https://r2.test/put/new" })
    const seen = await requests.matching("/media-library")
    expect(seen.map((r) => `${r.method} ${r.path}`)).toEqual(["POST /api/media-library/upload", `POST /api/media-library/${NEW}/confirm`])
    expect(seen[0].jsonBody).toMatchObject({
      file_size: 5, content_md5: md5("small"), original_md5: md5("a big original"), original_size: 14,
    })
  })

  /** Two picks of one video share a reservation: `ids` is what each reserve answers, `gone` the ones canceled. */
  function sharedReservation(ids: string[], gone: string[]) {
    let reserved = 0
    server.use(
      http.post(api("/api/media-library/upload"), () => HttpResponse.json({ asset_id: ids[reserved++], upload_url: null, multipart: true })),
      ...[...new Set(ids)].flatMap((id) => [
        http.get(api(`/api/media-library/${id}/parts`), () => HttpResponse.json({
          part_size: 100, received: [], upload_urls: { 1: `https://r2.test/${id}/1` },
        })),
        http.post(api(`/api/media-library/${id}/confirm`), () => gone.includes(id)
          ? HttpResponse.json({ detail: "Media not found" }, { status: 404 }) : HttpResponse.json(asset(id, false))),
      ]),
    )
  }
  const clip = () => new File(["a video"], "clip.mp4", { type: "video/mp4" })

  it("a resumable upload the same file's other pick already finished (404) ends as that file, nothing sent again", async () => {
    sharedReservation([NEW], [])
    xhr = installFakeXhr()

    const pending = uploadLibraryFile(clip())
    await vi.waitFor(() => expect(xhr!.requests).toHaveLength(1))
    xhr.last().succeed(404)

    await expect(pending).resolves.toMatchObject({ id: NEW })
    expect(xhr.requests).toHaveLength(1)
  })

  it("one the other pick canceled starts again on a reservation of its own", async () => {
    sharedReservation([KEPT, NEW], [KEPT])
    xhr = installFakeXhr()

    const pending = uploadLibraryFile(clip())
    await vi.waitFor(() => expect(xhr!.requests).toHaveLength(1))
    xhr.last().succeed(404)
    await vi.waitFor(() => expect(xhr!.requests).toHaveLength(2))
    expect(xhr.last().url).toBe(`https://r2.test/${NEW}/1`)
    xhr.last().succeed(200)

    await expect(pending).resolves.toMatchObject({ id: NEW })
  })
})

describe("library folders", () => {
  it("renames by PATCH and deletes by DELETE on the folder's own path", async () => {
    const requests = captureRequests()
    server.use(
      http.patch(api(`/api/media-library/folders/${FOLDER}`), () => HttpResponse.json({ id: FOLDER, parent_id: null, name: "Launch" })),
      http.delete(api(`/api/media-library/folders/${FOLDER}`), () => new HttpResponse(null, { status: 204 })),
    )

    await expect(renameLibraryFolder(FOLDER, "Launch")).resolves.toEqual({ id: FOLDER, parent_id: null, name: "Launch" })
    await deleteLibraryFolder(FOLDER)

    const seen = await requests.matching("/folders")
    expect(seen.map((r) => `${r.method} ${r.path}`)).toEqual([
      `PATCH /api/media-library/folders/${FOLDER}`, `DELETE /api/media-library/folders/${FOLDER}`,
    ])
    expect(seen[0].jsonBody).toEqual({ name: "Launch" })
  })
})
