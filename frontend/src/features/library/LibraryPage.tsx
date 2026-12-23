import { Link, useNavigate, useOutletContext, useSearchParams } from 'react-router-dom'
import { ArrowLeft, ArrowRight, Library, SearchX } from 'lucide-react'
import { ApiError, errorMessage } from '../../api/client'
import type { CurrentUser, LibraryResponse } from '../../api/types'
import { ErrorState } from '../../components/States'
import { LibraryGameRow } from './LibraryGameRow'
import { LibraryFilterControls } from './LibraryFilterControls'
import { LibrarySyncAction } from './LibrarySyncAction'
import { useSteamLibrary } from './useSteamLibrary'
import { LIBRARY_PAGE_SIZE, myLibraryPath, readLibraryFilters, readLibraryPage } from './libraryState'
import { formatLibrarySyncTime } from './syncTime'

function LibrarySkeleton() {
  return (
    <div role="status" aria-label="Loading library">
      <span className="sr-only">Loading library…</span>
      <div aria-hidden="true">
        {Array.from({ length: 6 }, (_, index) => (
          <div className="library-game-row" key={index}>
            <div className="artwork skeleton" />
            <div className="library-game-info">
              <div className="skeleton-line skeleton" />
              <div className="skeleton-short skeleton" />
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

function LibraryGames({ data, steamId }: { data: LibraryResponse; steamId: string }) {
  return (
    <div className="library-games">
      {data.games.map((game) => (
        <LibraryGameRow key={game.steam_app_id} game={game} steamId={steamId}
          preferencesAllowed={data.preference_writes_allowed} />
      ))}
    </div>
  )
}

export function LibraryPage() {
  const { steamid64: steamId } = useOutletContext<CurrentUser>()
  const [params] = useSearchParams()
  const page = readLibraryPage(params)
  const filters = readLibraryFilters(params)
  const filtered = !!(filters.minPlaytimeMinutes || filters.preference || filters.playedRecently)
  const navigate = useNavigate()
  const query = useSteamLibrary(steamId, LIBRARY_PAGE_SIZE, (page - 1) * LIBRARY_PAGE_SIZE, filters, {
    keepPreviousPage: true,
  })
  // Keep the controls steady while the new page loads.
  const data = query.isPlaceholderData ? undefined : query.data
  const unknown = query.error instanceof ApiError && query.error.status === 404

  return (
    <>
      <div className="discovery-content library-content" data-has-library="true">
        <div className="page-heading">
          <h1>Game Library</h1>
          <p>Browse your stored Steam games and recorded playtime.</p>
        </div>
        <section
          className="library-results"
          aria-labelledby="library-heading"
          aria-busy={query.isFetching}
        >
          <div className="section-heading library-results-heading">
            <h2 id="library-heading">Stored games</h2>
            {query.data && (
              <Link className="button secondary" to="/recommendations">
                View recommendations <ArrowRight size={16} aria-hidden="true" />
              </Link>
            )}
          </div>
          {query.data?.sync_allowed && (
            <LibrarySyncAction
              key={steamId}
              steamId={steamId}
              isRefreshing={query.isFetching}
              onRefresh={() => {
                void query.refetch({ cancelRefetch: false })
              }}
            />
          )}
          <LibraryFilterControls filters={filters} onChange={(next) => {
            void navigate(myLibraryPath(1, next))
          }} />
          {!data && (query.isFetching || query.isPending) ? (
            <LibrarySkeleton />
          ) : !data && query.isError ? (
            <ErrorState
              title={unknown ? 'No stored library found' : 'Library couldn’t be loaded'}
              message={errorMessage(query.error, 'library')}
              onRetry={() => {
                void query.refetch()
              }}
            />
          ) : (
            data && (
              <>
                {query.isError && (
                  <div className="library-refresh-warning" role="alert">
                    <p>
                      The displayed snapshot could not be refreshed. Refresh stored data before
                      making more changes.
                    </p>
                    <button
                      className="button secondary"
                      disabled={query.isFetching}
                      onClick={() => {
                        void query.refetch({ cancelRefetch: false })
                      }}
                    >
                      Refresh stored library
                    </button>
                  </div>
                )}
                {query.isFetching && (
                  <p className="library-recorded-note" role="status">
                    Refreshing stored library…
                  </p>
                )}
                <div className="library-overview">
                  <span>
                    {data.total_games} {filtered ? 'matching' : 'stored'} {data.total_games === 1 ? 'game' : 'games'}
                  </span>
                  {data.library_last_synced_at ? (
                    <span>
                      Last synced{' '}
                      <time dateTime={data.library_last_synced_at}>
                        {formatLibrarySyncTime(data.library_last_synced_at)}
                      </time>
                    </span>
                  ) : (
                    <span>Sync time unavailable</span>
                  )}
                </div>
                <p className="library-recorded-note">Playtime reflects the last stored sync.</p>
                {data.total_games === 0 && filtered ? (
                  <div className="feedback-state" role="status">
                    <SearchX size={28} aria-hidden="true" />
                    <h2>No games match these filters</h2>
                    <p>Change a filter to see more of your stored library.</p>
                    <Link className="button secondary" to={myLibraryPath()}>Show all stored games</Link>
                  </div>
                ) : data.total_games === 0 ? (
                  <div className="feedback-state" role="status">
                    <Library size={28} aria-hidden="true" />
                    <h2>No games stored for this library</h2>
                    <p>
                      No games are stored for your account yet.{' '}
                      {data.sync_allowed && 'Use Sync Library to request your visible Steam games. '}
                      Stored data does not establish whether your Steam library is empty.
                    </p>
                  </div>
                ) : data.games.length === 0 ? (
                  <div className="feedback-state" role="status">
                    <h2>No games on this page</h2>
                    <p>
                      {data.total_games} {filtered ? 'matching' : 'stored'} games are available.
                      Choose another page to browse them.
                    </p>
                    <Link className="button secondary" to={myLibraryPath(1, filters)}>
                      Return to first page
                    </Link>
                  </div>
                ) : (
                  <LibraryGames key={`${steamId}:${page}`} data={data} steamId={steamId} />
                )}
                <nav className="library-pagination" aria-label="Library pages">
                  <span role="status">
                    {data.games.length
                      ? `${data.offset + 1}–${data.offset + data.games.length} of ${data.total_games} games`
                      : `0 games shown · ${data.total_games} ${filtered ? 'matching' : 'stored'}`}
                  </span>
                  <div>
                    <button
                      className="button secondary"
                      disabled={data.offset === 0}
                      onClick={() => {
                        void navigate(
                          myLibraryPath(Math.max(1, Math.floor(data.offset / data.limit)), filters),
                        )
                      }}
                    >
                      <ArrowLeft size={14} aria-hidden="true" /> Previous
                    </button>
                    <button
                      className="button secondary"
                      disabled={data.offset + data.limit >= data.total_games}
                      onClick={() => {
                        void navigate(
                          myLibraryPath(Math.floor(data.offset / data.limit) + 2, filters),
                        )
                      }}
                    >
                      Next <ArrowRight size={14} aria-hidden="true" />
                    </button>
                  </div>
                </nav>
              </>
            )
          )}
        </section>
      </div>
    </>
  )
}
