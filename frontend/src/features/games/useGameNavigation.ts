import { useLayoutEffect } from 'react'
import type { MouseEvent } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { gamePath } from './gamePath'

interface GameReturn {
  path: string
  scrollY: number
  historyIndex: number
}

let pendingReturn: GameReturn | null = null

function readReturn(state: unknown): GameReturn | null {
  const value = (state as { gameReturn?: GameReturn } | null)?.gameReturn
  if (!value || typeof value.path !== 'string' ||
    !/^\/(?:discover|recommendations|library|saved-games|games\/[0-9]+)?(?:\?[^#]*)?(?:#.*)?$/.test(value.path) ||
    !Number.isFinite(value.scrollY) || value.scrollY < 0 ||
    !Number.isInteger(value.historyIndex) || value.historyIndex < 0) return null
  return value
}

export function isPlainNavigation(event: MouseEvent<HTMLAnchorElement>) {
  return !event.defaultPrevented && event.button === 0 &&
    !event.metaKey && !event.ctrlKey && !event.altKey && !event.shiftKey
}

export function useGameNavigation() {
  const location = useLocation()
  const navigate = useNavigate()
  const origin = readReturn(location.state)
  const returnPath = origin?.path ?? '/discover'
  const pathname = returnPath.split(/[?#]/)[0]
  const returnLabel = pathname === '/' ? 'Home'
    : pathname === '/recommendations' ? 'Recommendations'
    : pathname === '/library' ? 'Library'
    : pathname === '/saved-games' ? 'Saved Games'
    : pathname.startsWith('/games/') ? 'previous game' : 'Discover'

  function openGame(appId: number) {
    void navigate(gamePath(appId), { state: { gameReturn: {
      path: `${location.pathname}${location.search}${location.hash}`,
      scrollY: window.scrollY,
      historyIndex: window.history.state?.idx ?? 0,
    } satisfies GameReturn } })
    window.scrollTo({ top: 0, behavior: 'instant' })
  }

  function returnToSource(event: MouseEvent<HTMLAnchorElement>) {
    if (!origin || !isPlainNavigation(event)) return
    event.preventDefault()
    pendingReturn = origin
    if (window.history.state?.idx === origin.historyIndex + 1) void navigate(-1)
    else void navigate(origin.path, { replace: true })
  }

  return { openGame, returnPath, returnLabel, returnToSource }
}

/** Wait for cached results/session revalidation to restore the source page's height. */
export function useGameReturnScroll() {
  const location = useLocation()
  useLayoutEffect(() => {
    const target = pendingReturn
    pendingReturn = null
    if (!target || target.path !== `${location.pathname}${location.search}${location.hash}`) return
    const restore = () => window.scrollTo({ top: target.scrollY, behavior: 'instant' })
    const observer = new ResizeObserver(restore)
    const stop = () => {
      observer.disconnect()
      window.clearTimeout(timeout)
      window.cancelAnimationFrame(frame)
      window.removeEventListener('wheel', stop)
      window.removeEventListener('touchstart', stop)
      window.removeEventListener('pointerdown', stop)
      window.removeEventListener('keydown', stop)
    }
    observer.observe(document.body)
    restore()
    const frame = window.requestAnimationFrame(restore)
    const timeout = window.setTimeout(stop, 10_000)
    window.addEventListener('wheel', stop, { passive: true })
    window.addEventListener('touchstart', stop, { passive: true })
    window.addEventListener('pointerdown', stop, { passive: true })
    window.addEventListener('keydown', stop)
    return stop
  }, [location.key, location.pathname, location.search, location.hash])
}
