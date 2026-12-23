import { createContext } from 'react'

export interface SavedStatus {
  steamId: string | null
  savedIds?: ReadonlySet<number>
  unavailable?: boolean
  retry?: () => void
}

export const SavedStatusContext = createContext<SavedStatus | null>(null)
