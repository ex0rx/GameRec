import { useMutation, useMutationState, useQuery, useQueryClient } from '@tanstack/react-query'
import { getSavedGames, getSavedGameStatus, setGameSaved } from '../../api/client'
import type { SavedGameStatus } from '../../api/types'
import { isCurrentSession, privateRequest, readSessionGeneration } from '../auth/sessionCache'

const listKey = (steamId: string) => ['saved-games', steamId] as const
const statusKey = (steamId: string) => ['saved-game-status', steamId] as const
const mutationKey = (steamId: string, appId: number) => ['saved-game-write', steamId, appId] as const

export function useSavedGames(steamId: string, limit: number, offset: number) {
  const client = useQueryClient()
  return useQuery({
    queryKey: [...listKey(steamId), limit, offset],
    queryFn: ({ signal }) => privateRequest(client, steamId, readSessionGeneration(client),
      () => getSavedGames(limit, offset, signal)),
  })
}

export function useSavedGameStatus(steamId: string, gameIds: readonly number[]) {
  const client = useQueryClient()
  const ids = [...new Set(gameIds)].sort((a, b) => a - b)
  return useQuery({
    queryKey: [...statusKey(steamId), ids],
    queryFn: ({ signal }) => privateRequest(client, steamId, readSessionGeneration(client),
      () => getSavedGameStatus(ids, signal)),
    enabled: steamId !== '' && ids.length > 0,
  })
}

interface SavedChange {
  steamId: string
  appId: number
  saved: boolean
  generation: number
}

export function useSetGameSaved(steamId: string, appId: number) {
  const client = useQueryClient()
  const key = mutationKey(steamId, appId)
  const generation = readSessionGeneration(client)
  const { mutate } = useMutation({
    mutationKey: key,
    mutationFn: (change: SavedChange) => privateRequest(client, change.steamId, change.generation,
      () => setGameSaved(change.appId, change.saved)),
    onSuccess: async (_, change) => {
      const { steamId, appId, saved, generation } = change
      const stillCurrent = () => isCurrentSession(client, steamId, generation)
      if (!stillCurrent()) return
      const batches = {
        queryKey: statusKey(steamId),
        predicate: ({ queryKey }: { queryKey: readonly unknown[] }) =>
          Array.isArray(queryKey[2]) && queryKey[2].includes(appId),
      }
      await Promise.all([
        client.cancelQueries({ queryKey: listKey(steamId) }),
        client.cancelQueries(batches),
      ])
      if (!stillCurrent()) return
      client.setQueriesData<SavedGameStatus>(batches, (previous) => {
        if (!previous) return previous
        const ids = new Set(previous.saved_app_ids)
        if (saved) ids.add(appId)
        else ids.delete(appId)
        return { saved_app_ids: [...ids] }
      })
      await Promise.all([
        client.invalidateQueries({ queryKey: listKey(steamId) }),
        client.invalidateQueries(batches),
      ])
    },
  })
  const changes = useMutationState({
    filters: { mutationKey: key, exact: true },
    select: ({ state }) => ({
      status: state.status,
      change: state.variables as SavedChange | undefined,
    }),
  }).filter(({ change }) => change?.generation === generation)
  const latest = changes.at(-1)

  function save(saved: boolean) {
    if (!isCurrentSession(client, steamId, generation)) return
    if (client.getMutationCache().findAll({ mutationKey: key, exact: true, status: 'pending' }).length) return
    mutate({ steamId, appId, saved, generation })
  }

  return {
    save,
    pending: changes.some(({ status }) => status === 'pending'),
    failed: latest?.status === 'error',
    retry: () => {
      if (latest?.status === 'error' && latest.change) save(latest.change.saved)
    },
  }
}
