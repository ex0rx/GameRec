import { gamePath, parseSteamAppId } from '../games/gamePath'

/** Only a short-lived local destination is persisted; identity and tokens are not. */
export const LOGIN_DESTINATION_KEY = 'gamerec.auth.returnTo'
const LOGIN_DESTINATION_TTL = 10 * 60 * 1000
const destinations = ['/', '/discover', '/library', '/recommendations', '/saved-games'] as const
function isLoginDestination(path: unknown): path is string {
  if (typeof path !== 'string') return false
  if (destinations.some((destination) => destination === path)) return true
  const id = parseSteamAppId(path.split('/')[2])
  return id !== null && path === gamePath(id)
}

function destinationFor(pathname: string): string {
  if (pathname === '/library' || /^\/library\/[^/]+\/?$/.test(pathname)) return '/library'
  return pathname !== '/discover' && isLoginDestination(pathname) ? pathname : '/'
}

export function rememberLoginDestination(pathname: string, now = Date.now()): void {
  try {
    window.sessionStorage.setItem(
      LOGIN_DESTINATION_KEY,
      JSON.stringify({ path: destinationFor(pathname), createdAt: now }),
    )
  } catch {
    // Login still works when browser storage is unavailable; Home is the fallback.
  }
}

export function clearLoginDestination(): void {
  try {
    window.sessionStorage.removeItem(LOGIN_DESTINATION_KEY)
  } catch {
    // No session material is stored here and navigation must remain usable.
  }
}

export function consumeLoginDestination(now = Date.now()): string | null {
  try {
    const raw = window.sessionStorage.getItem(LOGIN_DESTINATION_KEY)
    clearLoginDestination()
    if (!raw) return null
    const entry: unknown = JSON.parse(raw)
    if (
      !entry ||
      typeof entry !== 'object' ||
      !('path' in entry) ||
      !isLoginDestination(entry.path) ||
      !('createdAt' in entry) ||
      typeof entry.createdAt !== 'number' ||
      !Number.isSafeInteger(entry.createdAt) ||
      entry.createdAt > now ||
      now - entry.createdAt > LOGIN_DESTINATION_TTL
    ) {
      return null
    }
    // Previous builds stored Discover for ordinary sign-in; Home replaces that default.
    return entry.path === '/discover' ? '/' : entry.path
  } catch {
    return null
  }
}
