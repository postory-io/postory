"use client"

import type { ComponentProps, ReactNode } from "react"

import { Hint } from "./tooltip"

/**
 * A list item with a hint, for a server-rendered page. `Hint` slots its child, and a child made on the server can
 * reach the browser's side as a lazy reference the slot refuses ("failed to slot"), which turned the whole page
 * into a 500: here the element is made on the client and only its contents come from the server.
 */
export function HintItem({ hint, ...props }: ComponentProps<"li"> & { hint: ReactNode }) {
  return (
    <Hint content={hint}>
      <li {...props} />
    </Hint>
  )
}
