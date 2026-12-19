"use client";

import { useContext, useEffect } from "react";
import {
  ReferenceDataContext,
  ReferenceDataLoadContext,
  type ReferenceDataContextType,
} from "@/contexts/ReferenceDataContext";

/**
 * Hook to access reference data for dropdowns
 * Must be used within a ReferenceDataProvider
 */
export function useReferenceData(): ReferenceDataContextType {
  const context = useContext(ReferenceDataContext);
  const ensureLoaded = useContext(ReferenceDataLoadContext);

  useEffect(() => {
    ensureLoaded();
  }, [ensureLoaded]);

  if (context === undefined) {
    throw new Error(
      "useReferenceData must be used within a ReferenceDataProvider"
    );
  }

  return context;
}
