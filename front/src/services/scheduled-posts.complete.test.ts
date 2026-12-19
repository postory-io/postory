/**
 * A post's whole delivery plan, read complete.
 *
 * The list route returns at most 500 rows a page, sorted by time, with the
 * total before paging, and takes at most 4,000 characters of post ids. A
 * composer plans from every row of its post, and the posts list's refresh asks
 * for every loaded post: both page until the total is read and split the ids
 * into batches the route takes.
 */
import { http, HttpResponse } from "msw"
import { describe, expect, it, vi } from "vitest"

import { backendScheduledPost } from "@/test/factories/backend"
import { api } from "@/test/msw/base"
import { server } from "@/test/msw/server"

import { listPostRows, listRowsForPosts } from "./scheduled-posts"

vi.setConfig({ testTimeout: 20_000 })

const uuid = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`

/** Serves `rows` in pages as the route does; records each request's query. */
function serve(rows: ReturnType<typeof backendScheduledPost>[]) {
  const queries: URLSearchParams[] = []
  server.use(
    http.get(api("/api/v1/scheduled-posts"), ({ request }) => {
      const query = new URL(request.url).searchParams
      queries.push(query)
      const wanted = query.get("post_ids")?.split(",") ?? (query.get("post_id") ? [query.get("post_id")!] : null)
      const mine = wanted ? rows.filter((row) => wanted.includes(row.post_id)) : rows
      const limit = Number(query.get("limit") ?? 100)
      const offset = Number(query.get("offset") ?? 0)
      return HttpResponse.json({ scheduled_posts: mine.slice(offset, offset + limit), total: mine.length })
    }),
  )
  return queries
}

describe("a post's whole plan", () => {
  it("one post: every page is read", async () => {
    const post = uuid(1)
    const rows = Array.from({ length: 1203 }, (_, index) =>
      backendScheduledPost({ id: uuid(10_000 + index), post_id: post }))
    serve(rows)
    expect((await listPostRows(post)).length).toBe(1203)
  })

  it("the list's posts: ids in batches the route takes, each read to its end", async () => {
    const posts = Array.from({ length: 150 }, (_, index) => uuid(index + 1))
    const rows = posts.flatMap((post, index) =>
      Array.from({ length: 5 }, (_, n) => backendScheduledPost({ id: uuid(50_000 + index * 10 + n), post_id: post })))
    const queries = serve(rows)
    const read = await listRowsForPosts(posts)
    expect(read.length).toBe(750)
    for (const query of queries) expect((query.get("post_ids") ?? "").length).toBeLessThanOrEqual(4000)
  })
})
