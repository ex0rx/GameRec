import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { suggestGameTitles } from '../../api/client'

export function eligibleTitleQuery(query: string) {
  return query.length >= 3 && query.length <= 500 && /[\p{L}\p{N}]{3}/u.test(query)
}

export function useTitleSuggestions(value: string, open: boolean) {
  const clean = value.trim().toLowerCase()
  const [debounced, setDebounced] = useState('')
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(clean), 250)
    return () => window.clearTimeout(timer)
  }, [clean])
  const eligible = eligibleTitleQuery(clean)
  const current = clean === debounced
  const query = useQuery({
    queryKey: ['title-suggestions', debounced, 8],
    queryFn: ({ signal }) => suggestGameTitles(debounced, signal),
    enabled: open && eligible && current,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })
  return {
    ...query,
    eligible,
    waiting: eligible && (!current || query.isFetching || query.isPending),
    suggestions: current && !query.isFetching && query.isSuccess ? query.data.suggestions : [],
    failed: current && query.isError,
  }
}
