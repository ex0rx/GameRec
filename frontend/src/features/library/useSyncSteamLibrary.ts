import { useMutation, useMutationState, useQueryClient } from '@tanstack/react-query'
import { syncSteamLibrary, waitForHostedApi } from '../../api/client'
import { hostedDeployment } from '../../api/hosted'
import type { LibrarySyncResponse } from '../../api/types'
import { validLibrarySteamId } from './libraryState'
import { isCurrentSession, privateRequest, readSessionGeneration } from '../auth/sessionCache'
import { resetRecommendationExplanations } from '../recommendations/useRecommendationExplanation'
import { gameLibraryContextKey } from '../games/useGameDetails'

export function librarySyncMutationKey(steamId: string) {
  return ['library-sync', steamId.trim()] as const
}

export function useSyncSteamLibrary(steamId: string) {
  const id = steamId.trim()
  const queryClient = useQueryClient()
  const generation = readSessionGeneration(queryClient)
  const mutationKey = librarySyncMutationKey(id)
  const mutation = useMutation({
    mutationKey,
    mutationFn: async ({ steamId, generation }: { steamId: string; generation: number }) => {
      if (hostedDeployment) await privateRequest(queryClient, steamId, generation, waitForHostedApi)
      return privateRequest(queryClient, steamId, generation, () => syncSteamLibrary(steamId))
    },
    onMutate: (original) => ({ generation: original.generation }),
    retry: false,
    onSuccess: async (_result, original, context) => {
      const originalId = original.steamId
      if (!isCurrentSession(queryClient, originalId, context.generation)) return
      await resetRecommendationExplanations(queryClient, originalId,
        () => isCurrentSession(queryClient, originalId, context.generation))
      if (!isCurrentSession(queryClient, originalId, context.generation)) return
      const recommendationKey = ['recommendations', originalId]
      await Promise.all([
        queryClient.cancelQueries({ queryKey: gameLibraryContextKey(originalId) }),
        queryClient.cancelQueries({ queryKey: recommendationKey }),
      ])
      if (!isCurrentSession(queryClient, originalId, context.generation)) return
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['steam-library', originalId] }),
        queryClient.invalidateQueries({ queryKey: recommendationKey }),
        queryClient.invalidateQueries({ queryKey: gameLibraryContextKey(originalId) }),
      ])
    },
  })
  // Mutation-cache state survives leaving this page while a sync is still running.
  const states = useMutationState({
    filters: { mutationKey, exact: true },
    select: (entry) => ({
      status: entry.state.status,
      submittedAt: entry.state.submittedAt,
      data: entry.state.data as LibrarySyncResponse | undefined,
      error: entry.state.error,
    }),
  })
  const latest = states.reduce<(typeof states)[number] | undefined>(
    (previous, current) =>
      !previous || current.submittedAt >= previous.submittedAt ? current : previous,
    undefined,
  )
  const isPending = states.some((entry) => entry.status === 'pending')

  function sync() {
    if (!isCurrentSession(queryClient, id, generation)) return
    if (!validLibrarySteamId(id)) return
    // Check the cache at click time too, so rapid clicks cannot start duplicate work.
    if (
      queryClient.getMutationCache().findAll({ mutationKey, exact: true, status: 'pending' }).length
    )
      return
    mutation.mutate({ steamId: id, generation })
  }

  return {
    sync,
    isPending,
    data: latest?.status === 'success' ? latest.data : undefined,
    error: latest?.status === 'error' ? latest.error : null,
  }
}
