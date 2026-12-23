import { useQuery, useQueryClient } from '@tanstack/react-query'
import { getSteamLibrary } from '../../api/client'
import type { LibraryFilters } from '../../api/types'
import { LIBRARY_PAGE_SIZE, validLibrarySteamId } from './libraryState'
import { privateRequest, readSessionGeneration } from '../auth/sessionCache'

export function libraryQueryKey(
  steamId: string | null | undefined,
  limit = LIBRARY_PAGE_SIZE,
  offset = 0,
  filters: LibraryFilters = {},
) {
  return ['steam-library', steamId?.trim() ?? '', { limit, offset, ...filters }] as const
}

export function useSteamLibrary(
  steamId: string | null | undefined,
  limit = LIBRARY_PAGE_SIZE,
  offset = 0,
  filters: LibraryFilters = {},
  { keepPreviousPage = false } = {},
) {
  const client = useQueryClient()
  const queryKey = libraryQueryKey(steamId, limit, offset, filters)
  return useQuery({
    queryKey,
    queryFn: ({ signal }) => privateRequest(client, queryKey[1], readSessionGeneration(client),
      () => getSteamLibrary(queryKey[1], queryKey[2], signal)),
    placeholderData: (previous, previousQuery) =>
      keepPreviousPage && previousQuery?.queryKey[1] === queryKey[1] ? previous : undefined,
    enabled: validLibrarySteamId(queryKey[1]),
  })
}
