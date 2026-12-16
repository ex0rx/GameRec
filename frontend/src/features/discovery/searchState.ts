export interface SearchState {
  query: string
  genres: string
  categories: string
  release_year_from: string
  release_year_to: string
  min_reviews: string
  limit: string
}

export const examples = [
  {
    title: 'A world to get lost in',
    query: 'Open-world RPG with deep character progression and a strong story',
    artwork: { appId: 292030, name: 'The Witcher 3: Wild Hunt' },
    summary: 'Story-rich open worlds',
  },
  {
    title: 'Better with a friend',
    query: 'Cooperative survival crafting game with challenging bosses',
    artwork: { appId: 892970, name: 'Valheim' },
    summary: 'Co-op survival and crafting',
  },
  {
    title: 'Straight into the action',
    query: 'Fast-paced first-person shooter with intense combat',
    artwork: { appId: 1237970, name: 'Titanfall 2' },
    summary: 'Fast-paced first-person shooters',
  },
  {
    title: 'Stories worth playing',
    query: 'story rich games',
    artwork: { appId: 1091500, name: 'Cyberpunk 2077' },
    summary: 'Narrative-driven games',
  },
  {
    title: 'Competitive multiplayer',
    query: 'competitive shooter',
    artwork: { appId: 730, name: 'Counter-Strike 2' },
    summary: 'PvP shooters',
  },
  {
    title: 'Share the story',
    query: 'well reviewed story-rich co-op campaign',
    artwork: { appId: 2001120, name: 'Split Fiction' },
    summary: 'Story-rich games with co-op',
  },
]

// Common labels present in the Steam metadata audit. Custom labels still work.
export const genreSuggestions = ['Action', 'Adventure', 'RPG', 'Simulation', 'Strategy']
export const categorySuggestions = ['Single-player', 'Online Co-op', 'Online PvP']

export function splitSearchTerms(value: string) {
  return value.split(',').map((term) => term.trim()).filter(Boolean)
}

export function clearSearchFilters(state: SearchState): SearchState {
  return { ...state, genres: '', categories: '', release_year_from: '', release_year_to: '', min_reviews: '' }
}

export function describeSearchFilters(state: SearchState) {
  const { release_year_from: from, release_year_to: through, min_reviews: minimumReviews } = state
  const years = from && through ? `Released ${from}–${through}` : from ? `Released from ${from}` : through ? `Released through ${through}` : ''

  return [
    ...splitSearchTerms(state.genres),
    ...splitSearchTerms(state.categories),
    years,
    minimumReviews && `${minimumReviews} or more reviews`,
  ].filter(Boolean)
}

export function readSearchState(params: URLSearchParams): SearchState {
  return {
    query: params.get('query') || '',
    genres: params.getAll('genres').join(', '),
    categories: params.getAll('categories').join(', '),
    release_year_from: params.get('release_year_from') || '',
    release_year_to: params.get('release_year_to') || '',
    min_reviews: params.get('min_reviews') || '',
    limit: params.get('limit') || '20',
  }
}

export function searchParams(state: SearchState): URLSearchParams {
  const params = new URLSearchParams({ query: state.query.trim(), limit: state.limit })
  for (const key of ['genres', 'categories'] as const) {
    for (const label of splitSearchTerms(state[key])) {
      params.append(key, label)
    }
  }
  for (const key of ['release_year_from', 'release_year_to', 'min_reviews'] as const) {
    if (state[key]) params.set(key, state[key])
  }
  return params
}

export interface SearchError {
  field: keyof SearchState
  message: string
}

export function validateSearch(state: SearchState): SearchError | null {
  if (!state.query.trim()) return { field: 'query', message: 'Describe what you would like to play.' }
  if (state.query.trim().length > 500) return { field: 'query', message: 'Keep your search to 500 characters or fewer.' }
  if (!['20', '50', '100'].includes(state.limit)) return { field: 'limit', message: 'Choose 20, 50 or 100 results.' }
  for (const key of ['release_year_from', 'release_year_to'] as const) {
    const value = state[key]
    if (value && (!/^\d+$/.test(value) || Number(value) < 1 || Number(value) > 9999)) {
      return { field: key, message: 'Release years must be whole numbers between 1 and 9999.' }
    }
  }
  if (
    state.release_year_from &&
    state.release_year_to &&
    Number(state.release_year_from) > Number(state.release_year_to)
  ) {
    return { field: 'release_year_to', message: 'The earliest release year must not be later than the latest year.' }
  }
  if (
    state.min_reviews &&
    (!/^\d+$/.test(state.min_reviews) || !Number.isSafeInteger(Number(state.min_reviews)))
  ) {
    return { field: 'min_reviews', message: 'Minimum reviews must be a non-negative whole number.' }
  }
  return null
}
