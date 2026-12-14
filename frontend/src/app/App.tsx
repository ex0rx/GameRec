import { useEffect, useRef, useState } from 'react'
import { ArrowUpRight, Bookmark, Compass, House, Library, ListFilter, MoveUpRight } from 'lucide-react'
import { Link, Navigate, NavLink, Route, Routes, useLocation } from 'react-router-dom'
import { DiscoveryPage } from '../features/discovery/DiscoveryPage'
import { discoverSearchEnabled } from '../features/discovery/discoverSearchEnabled'
import { RecommendationsPage } from '../features/recommendations/RecommendationsPage'
import { LibraryPage } from '../features/library/LibraryPage'
import { AccountControl } from '../features/auth/AccountControl'
import { LegacyLibraryRoute, LoginReturn, RequireAuth } from '../features/auth/AuthBoundary'
import { consumeLoginDestination } from '../features/auth/authNavigation'
import { HomePage } from '../features/home/HomePage'
import { ShellHeader } from '../components/ShellHeader'
import { SavedGamesPage } from '../features/saved-games/SavedGamesPage'
import { GameDetailsPage } from '../features/games/GameDetailsPage'
import { useGameReturnScroll } from '../features/games/useGameNavigation'

/** Resolve one-use login intent before mounting Home's private data queries. */
function HomeEntry() {
  const consumed = useRef(false)
  const [destination, setDestination] = useState<string | null>()
  useEffect(() => {
    if (consumed.current) return
    consumed.current = true
    setDestination(consumeLoginDestination())
  }, [])
  if (destination === undefined) {
    return <section className="feedback-state auth-state" role="status">Preparing Home…</section>
  }
  if (destination && destination !== '/') return <Navigate to={destination} replace />
  return <HomePage />
}

export function App() {
  useGameReturnScroll()
  const location = useLocation()
  return (
    <div className="app-shell">
      <LoginReturn />
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <aside className="sidebar">
        <Link to="/" className="brand" aria-label="GameRec home">
          <span className="brand-mark" aria-hidden="true">
            g<span>.</span>
          </span>
          <span>
            GameRec<span className="brand-caption">A different way to find games</span>
          </span>
        </Link>
        <AccountControl />
        <div className="nav-label">Your next session</div>
        <nav aria-label="Primary navigation" className="primary-nav">
          <NavLink to="/" end>
            <House size={18} aria-hidden="true" /> Home
          </NavLink>
          {discoverSearchEnabled && (
            <NavLink to="/discover">
              <Compass size={18} aria-hidden="true" /> Discover
            </NavLink>
          )}
          <NavLink to="/recommendations">
            <ListFilter size={18} aria-hidden="true" /> Recommendations
          </NavLink>
          <NavLink to="/library">
            <Library size={18} aria-hidden="true" /> Library
          </NavLink>
          <NavLink to="/saved-games">
            <Bookmark size={18} aria-hidden="true" /> Saved Games
          </NavLink>
        </nav>
        <div className="sidebar-note">
          <span className="small-label">Built around your taste</span>
          <p>Start with what you want to play. Find something worth your time.</p>
          <a href="https://store.steampowered.com/" target="_blank" rel="noreferrer">
            Browse Steam <ArrowUpRight size={14} aria-hidden="true" />
          </a>
        </div>
      </aside>
      <main id="main" className="main-content" tabIndex={-1}>
        <ShellHeader />
        <Routes>
          <Route path="/discover" element={<DiscoveryPage />} />
          <Route path="/games/:steamAppId" element={<GameDetailsPage />} />
          <Route element={<RequireAuth key={location.pathname}
            signedOutRedirect={location.pathname === '/' ? '/discover' : undefined} />}>
            <Route path="/" element={<HomeEntry />} />
            <Route path="/recommendations" element={<RecommendationsPage />} />
            <Route path="/library" element={<LibraryPage />} />
            <Route path="/saved-games" element={<SavedGamesPage />} />
            <Route path="/library/:steamid64" element={<LegacyLibraryRoute />} />
          </Route>
          <Route
            path="*"
            element={
              <section className="not-found">
                <span className="small-label">404</span>
                <h1>Page not found</h1>
                <Link to="/discover">
                  Back to Discover <MoveUpRight size={16} aria-hidden="true" />
                </Link>
              </section>
            }
          />
        </Routes>
      </main>
    </div>
  )
}
