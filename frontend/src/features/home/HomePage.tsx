import { ArrowRight } from 'lucide-react'
import { Link, useOutletContext } from 'react-router-dom'
import type { CurrentUser } from '../../api/types'
import { ApiError, errorMessage } from '../../api/client'
import { ErrorState, ResultSkeleton } from '../../components/States'
import { LibrarySyncAction } from '../library/LibrarySyncAction'
import { formatLibrarySyncTime } from '../library/syncTime'
import { useSteamLibrary } from '../library/useSteamLibrary'
import { RecommendationGameGrid } from '../recommendations/RecommendationGameGrid'
import { useRecommendations } from '../recommendations/useRecommendations'
import './home.css'

export function HomePage() {
  const { steamid64: steamId } = useOutletContext<CurrentUser>()
  const library = useSteamLibrary(steamId, 1, 0)
  const recommendations = useRecommendations(steamId)
  const preview = recommendations.data?.games.slice(0, 6)
  const data = library.data
  const noImport = data?.total_games === 0 && data.library_last_synced_at === null
  const unknown = library.error instanceof ApiError && library.error.status === 404

  function refreshLibrary() {
    void library.refetch({ cancelRefetch: false })
  }

  return (
    <>
      <div className="discovery-content home-content">
        <div className="page-heading home-welcome">
          <span className="small-label">Home</span>
          <h1>Welcome back</h1>
          <p>Your games, and what to play next.</p>
        </div>

        <section className="home-library" aria-labelledby="home-library-heading" aria-busy={library.isFetching}>
          <div className="section-heading home-section-heading">
            <h2 id="home-library-heading">Your Steam Library</h2>
            <Link className="home-section-link" to="/library">
              View Library <ArrowRight size={14} aria-hidden="true" />
            </Link>
          </div>
          {!data && (library.isPending || library.isFetching) ? (
            <div className="home-library-skeleton" role="status" aria-label="Loading library summary">
              <span className="sr-only">Loading library summary…</span>
              <div className="skeleton-line skeleton" aria-hidden="true" />
              <div className="skeleton-short skeleton" aria-hidden="true" />
            </div>
          ) : !data && library.isError ? (
            <ErrorState
              title={unknown ? 'No stored library found' : 'Library summary couldn’t be loaded'}
              message={errorMessage(library.error, 'library')}
              onRetry={refreshLibrary}
            />
          ) : data && (
            <>
              <div className="home-library-summary">
                <p className="home-library-count">
                  {data.total_games} {data.total_games === 1 ? 'stored game' : 'stored games'}
                </p>
                {data.library_last_synced_at ? (
                  <p className="home-library-time">
                    Last synced <time dateTime={data.library_last_synced_at}>
                      {formatLibrarySyncTime(data.library_last_synced_at)}
                    </time>
                  </p>
                ) : <p className="home-library-time">Sync time unavailable</p>}
              </div>
              {noImport ? (
                <p className="home-library-note">
                  No Steam library import is recorded yet. Sync your visible Steam games to get started.
                </p>
              ) : data.total_games === 0 ? (
                <p className="home-library-note">
                  No games are stored for this account. Stored data does not establish whether your Steam library is empty.
                </p>
              ) : null}
              {library.isFetching && <p className="home-library-note" role="status">Refreshing stored library…</p>}
              {library.isError && (
                <div className="library-refresh-warning" role="alert">
                  <p>The displayed snapshot could not be refreshed. Refresh stored data before making more changes.</p>
                  <button className="button secondary" disabled={library.isFetching} onClick={refreshLibrary}>
                    Refresh stored library
                  </button>
                </div>
              )}
              {data.sync_allowed && (
                <LibrarySyncAction key={steamId} steamId={steamId}
                  isRefreshing={library.isFetching} onRefresh={refreshLibrary}
                  pendingMessage="Syncing with Steam. You can keep browsing while your library syncs." />
              )}
            </>
          )}
        </section>

        <section className="home-recommendations" aria-labelledby="home-recommendations-heading" aria-busy={recommendations.isFetching}>
          <div className="section-heading home-section-heading">
            <div>
              <h2 id="home-recommendations-heading">What to play next</h2>
              <p className="home-section-note">Suggestions informed by your stored library and preferences.</p>
            </div>
            <Link className="home-section-link" to="/recommendations">
              View all recommendations <ArrowRight size={14} aria-hidden="true" />
            </Link>
          </div>
          {preview && recommendations.isFetching && (
            <p className="home-section-note" role="status">Refreshing suggestions…</p>
          )}
          {preview && recommendations.isError && !recommendations.isFetching && (
            <div className="library-refresh-warning" role="alert">
              <p>Could not refresh recommendations. Showing the last results.</p>
              <button className="button secondary" onClick={() => { void recommendations.refetch() }}>
                Retry recommendations
              </button>
            </div>
          )}
          {!preview && (recommendations.isPending || recommendations.isFetching) ? (
            <ResultSkeleton label="Loading recommendation preview" />
          ) : !preview && recommendations.isError ? (
            <ErrorState title="Recommendations couldn’t be loaded"
              message={errorMessage(recommendations.error, 'recommendation')}
              onRetry={() => { void recommendations.refetch() }} />
          ) : preview?.length === 0 ? (
            <div className="feedback-state home-empty" role="status">
              <h3>No recommendations available yet</h3>
              <p>Sync your visible Steam library or rate owned games in Library. Suggestions also need usable stored embeddings and eligible games.</p>
              <p>This does not mean your Steam library is empty.</p>
            </div>
          ) : preview && (
            <RecommendationGameGrid key={steamId} steamId={steamId} games={preview} />
          )}
        </section>
        <footer className="discovery-footer"><span>GameRec</span><span>Find something worth playing.</span></footer>
      </div>
    </>
  )
}
