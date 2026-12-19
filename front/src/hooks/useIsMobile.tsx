"use client"

import * as React from "react"

const MOBILE_BREAKPOINT = 768

const IsMobileOverrideContext = React.createContext<boolean | undefined>(undefined)

export function IsMobileOverrideProvider({
  value,
  children,
}: {
  value: boolean
  children: React.ReactNode
}) {
  return (
    <IsMobileOverrideContext.Provider value={value}>
      {children}
    </IsMobileOverrideContext.Provider>
  )
}

export function useIsMobile() {
  const override = React.useContext(IsMobileOverrideContext)
  const [isMobile, setIsMobile] = React.useState<boolean | undefined>(undefined)

  React.useEffect(() => {
    if (override !== undefined) return
    const mql = window.matchMedia(`(max-width: ${MOBILE_BREAKPOINT - 1}px)`)

    const onChange = () => {
      setIsMobile(window.innerWidth < MOBILE_BREAKPOINT)
    }

    mql.addEventListener("change", onChange)
    setIsMobile(window.innerWidth < MOBILE_BREAKPOINT)

    return () => mql.removeEventListener("change", onChange)
  }, [override])

  if (override !== undefined) return override
  return isMobile
}
