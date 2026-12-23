import type { LibraryFilters } from '../../api/types'

export const LIBRARY_PAGE_SIZE = 50
export const PLAYTIME_FILTER_HOURS = [1, 5, 10, 50, 100]

/** Syntactic validation only; this does not verify an account or its ownership. */
export function validLibrarySteamId(value: string | null | undefined): boolean {
  return /^[0-9]{17}$/.test(value?.trim() ?? '')
}

export function readLibraryPage(params: URLSearchParams): number {
  const raw = params.get('page')
  if (!raw || !/^[1-9][0-9]*$/.test(raw)) return 1
  const page = Number(raw)
  return Number.isSafeInteger(page) && Number.isSafeInteger((page - 1) * LIBRARY_PAGE_SIZE)
    ? page
    : 1
}

export function libraryPath(steamId: string, page = 1): string {
  return `/library/${encodeURIComponent(steamId.trim())}${page > 1 ? `?page=${page}` : ''}`
}

export function readLibraryFilters(params: URLSearchParams): LibraryFilters {
  const minutes = Number(params.get('min_playtime_minutes'))
  const preference = params.get('preference')
  return {
    minPlaytimeMinutes: PLAYTIME_FILTER_HOURS.includes(minutes / 60) ? minutes : undefined,
    preference: preference === 'liked' || preference === 'disliked' ? preference : undefined,
    playedRecently: params.get('played_recently') === 'true' || undefined,
  }
}

/** The signed-in Library never needs an account identifier in its address. */
export function myLibraryPath(page = 1, filters: LibraryFilters = {}): string {
  const params = new URLSearchParams()
  if (page > 1) params.set('page', String(page))
  if (filters.minPlaytimeMinutes !== undefined) {
    params.set('min_playtime_minutes', String(filters.minPlaytimeMinutes))
  }
  if (filters.preference) params.set('preference', filters.preference)
  if (filters.playedRecently) params.set('played_recently', 'true')
  return params.size ? `/library?${params.toString()}` : '/library'
}
