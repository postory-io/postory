import { afterEach, describe, expect, it, vi } from "vitest"
import { notifyPostChanged, onPostChanged, POST_CHANGED_CHANNEL } from "./postChanged"

const offs: (() => void)[] = []
afterEach(() => { offs.splice(0).forEach((off) => off()) })

describe("postChanged", () => {
  it("tells every listener of this tab once", async () => {
    const a = vi.fn(), b = vi.fn()
    offs.push(onPostChanged(a), onPostChanged(b))
    notifyPostChanged({ postId: "p1", from: "me" })
    await new Promise((resolve) => setTimeout(resolve, 30))
    expect(a.mock.calls).toEqual([[{ postId: "p1", from: "me" }]])
    expect(b).toHaveBeenCalledTimes(1)
  })

  it("reaches another tab and hears it, never a message with no post", async () => {
    const heard = vi.fn(), otherTab = vi.fn()
    offs.push(onPostChanged(heard))
    const other = new BroadcastChannel(POST_CHANGED_CHANNEL)
    other.onmessage = (event: MessageEvent) => otherTab(event.data)
    offs.push(() => other.close())
    notifyPostChanged({ postId: "p1" })
    other.postMessage({ nothing: true })
    other.postMessage({ postId: "p2", from: "tab-2" })
    await vi.waitFor(() => expect(heard).toHaveBeenCalledTimes(2))
    expect(heard).toHaveBeenLastCalledWith({ postId: "p2", from: "tab-2" })
    await vi.waitFor(() => expect(otherTab).toHaveBeenCalledWith({ postId: "p1" }))
  })
})
