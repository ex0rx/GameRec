import { useEffect, useRef, useState } from 'react'
import { Bookmark, Compass, House, Library, ListFilter, MoveUpRight } from 'lucide-react'
import { Link, Navigate, NavLink, Route, Routes, useLocation } from 'react-router-dom'
import { DiscoveryPage } from '../features/discovery/DiscoveryPage'
import { discoverSearchEnabled } from '../features/discovery/discoverSearchEnabled'
import { RecommendationsPage } from '../features/recommendations/RecommendationsPage'
import { LibraryPage } from '../features/library/LibraryPage'
import { AccountControl } from '../features/auth/AccountControl'
import { LegacyLibraryRoute, LoginReturn, RequireAuth } from '../features/auth/AuthBoundary'
import { consumeLoginDestination } from '../features/auth/authNavigation'
import { HomePage } from '../features/home/HomePage'
import { GuestHomePage } from '../features/home/GuestHomePage'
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
        <Link to="/" className="brand" aria-label="gamerec home">
          <svg
            className="brand-crest"
            viewBox="0 0 28 41"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.65"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M10 7Q6 9 2 9v8c0 6 4 10 10 13M18 7q4 2 8 2v8c0 6-4 10-10 13" />
            <path d="M12 33V8l2-6 2 6v25M8 31q0 2 2 2h8q2 0 2-2m-6 2v6" />
          </svg>
          <span><span className="brand-accent">g</span>ame<span className="brand-accent">r</span>ec</span>
        </Link>
        <AccountControl />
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
            <ListFilter size={18} aria-hidden="true" />
            <span className="nav-full-label">Recommendations</span>
            <span className="nav-short-label">For you</span>
          </NavLink>
          <NavLink to="/library">
            <Library size={18} aria-hidden="true" /> Library
          </NavLink>
          <NavLink to="/saved-games" aria-label="Saved Games">
            <Bookmark size={18} aria-hidden="true" />
            <span className="nav-full-label">Saved Games</span>
            <span className="nav-short-label" aria-hidden="true">Saved</span>
          </NavLink>
        </nav>
      </aside>
      <main id="main" className="main-content" tabIndex={-1}>
        <ShellHeader />
        <Routes>
          <Route path="/discover" element={<DiscoveryPage />} />
          <Route path="/games/:steamAppId" element={<GameDetailsPage />} />
          <Route element={<RequireAuth publicFallback={<GuestHomePage />} />}>
            <Route path="/" element={<HomeEntry />} />
          </Route>
          <Route element={<RequireAuth key={location.pathname} />}>
            <Route path="/recommendations" element={<RecommendationsPage />} />
            <Route path="/library" element={<LibraryPage />} />
            <Route path="/saved-games" element={<SavedGamesPage />} />
            <Route path="/library/:steamid64" element={<LegacyLibraryRoute />} />
          </Route>
          <Route
            path="*"
            element={
              <section className="not-found">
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
