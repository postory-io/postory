import { useState, useCallback } from "react"

export function useChatMessage() {
  const [chatMessage, setChatMessage] = useState("")

  const handleQuoteText = useCallback((text: string) => {
    const quotedLines = text.split("\n").map(line => `> ${line}`).join("\n")
    setChatMessage(prev => {
      const trimmed = prev.trimEnd()
      return trimmed.length > 0 ? `${trimmed}\n\n${quotedLines}\n` : `${quotedLines}\n`
    })
  }, [])

  return { chatMessage, setChatMessage, handleQuoteText }
}
