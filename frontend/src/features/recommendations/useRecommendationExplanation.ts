import { CancelledError, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo } from 'react'
import type { QueryClient } from '@tanstack/react-query'
import { explainRecommendation } from '../../api/client'
import { isCurrentSession, privateRequest, readSessionGeneration } from '../auth/sessionCache'

export function recommendationExplanationKey(steamId: string, appId?: number) {
  return appId === undefined
    ? ['recommendation-explanation', steamId] as const
    : ['recommendation-explanation', steamId, appId] as const
}

/** Disabled observers clear immediately and never regenerate after a history change. */
export async function resetRecommendationExplanations(
  client: QueryClient,
  steamId: string,
  stillCurrent: () => boolean,
) {
  const queryKey = recommendationExplanationKey(steamId)
  await client.cancelQueries({ queryKey })
  if (stillCurrent()) await client.resetQueries({ queryKey })
}

export function useRecommendationExplanation(steamId: string, appId: number) {
  const client = useQueryClient()
  const options = useMemo(() => ({
    queryKey: recommendationExplanationKey(steamId, appId),
    queryFn: ({ signal }: { signal: AbortSignal }) => privateRequest(
      client, steamId, readSessionGeneration(client), async () => {
        try {
          const result = await explainRecommendation(appId, signal)
          if (signal.aborted) throw new CancelledError()
          return result
        } catch (error) {
          if (signal.aborted) throw new CancelledError()
          throw error
        }
      },
    ),
    retry: false,
    staleTime: Infinity,
    refetchOnMount: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  } as const), [client, steamId, appId])
  const query = useQuery({ ...options, enabled: false })

  const request = useCallback(() => {
    if (!isCurrentSession(client, steamId, readSessionGeneration(client))) return
    // fetchQuery also deduplicates identical requests across observers/drawers.
    void client.fetchQuery(options).catch(() => {})
  }, [client, steamId, options])

  return { ...query, request }
}
