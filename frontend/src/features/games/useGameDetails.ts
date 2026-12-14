import { useQuery, useQueryClient } from '@tanstack/react-query'
import { getGameDetails, getGameLibraryContext } from '../../api/client'
import { privateRequest, readSessionGeneration } from '../auth/sessionCache'
import { validLibrarySteamId } from '../library/libraryState'
import { parseSteamAppId } from './gamePath'

export function gameDetailsKey(appId: number | null) {
  return ['game-details', appId] as const
}

export function gameLibraryContextKey(steamId: string, appId?: number) {
  return appId === undefined ? ['library-game', steamId] as const
    : ['library-game', steamId, appId] as const
}

export function useGameDetails(appId: number | null) {
  return useQuery({
    queryKey: gameDetailsKey(appId),
    queryFn: ({ signal }) => {
      if (appId === null) throw new Error('A valid game ID is required')
      return getGameDetails(appId, signal)
    },
    enabled: appId !== null && parseSteamAppId(String(appId)) !== null,
  })
}

export function useGameLibraryContext(steamId: string, appId: number) {
  const client = useQueryClient()
  const id = steamId.trim()
  return useQuery({
    queryKey: gameLibraryContextKey(id, appId),
    queryFn: ({ signal }) => privateRequest(client, id, readSessionGeneration(client),
      () => getGameLibraryContext(id, appId, signal)),
    enabled: validLibrarySteamId(id) && parseSteamAppId(String(appId)) !== null,
  })
}
