import type { ReactNode } from 'react'
import { useIsMutating, useQuery, useQueryClient } from '@tanstack/react-query'
import { currentUserOptions } from '../auth/useCurrentUser'
import { logoutKey } from '../auth/sessionCache'
import { SavedStatusContext } from './SavedStatusContext'
import { useSavedGameStatus } from './useSavedGames'

export function SavedStatusScope({ gameIds, children }: { gameIds: readonly number[]; children: ReactNode }) {
  const client = useQueryClient()
  // The shell owns session revalidation. Adding result cards must not trigger it again.
  const user = useQuery({ ...currentUserOptions(client), enabled: false })
  const signingOut = useIsMutating({ mutationKey: logoutKey }) > 0
  const ready = !signingOut && user.isSuccess && !user.isFetching
  const steamId = ready ? user.data?.steamid64 ?? null : null
  const status = useSavedGameStatus(steamId ?? '', gameIds)
  const value = ready ? {
    steamId,
    savedIds: status.data && new Set(status.data.saved_app_ids),
    unavailable: status.isError,
    retry: () => { void status.refetch() },
  } : null
  return <SavedStatusContext.Provider value={value}>{children}</SavedStatusContext.Provider>
}
