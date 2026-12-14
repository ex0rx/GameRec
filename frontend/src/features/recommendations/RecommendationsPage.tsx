import { useOutletContext } from 'react-router-dom'
import { Library, RefreshCw } from 'lucide-react'
import type { CurrentUser } from '../../api/types'
import { errorMessage } from '../../api/client'
import { RecommendationGameGrid } from './RecommendationGameGrid'
import { ErrorState, ResultSkeleton } from '../../components/States'
import { useRecommendations } from './useRecommendations'

export function RecommendationsPage() {
  const { steamid64: steamId } = useOutletContext<CurrentUser>()
  const query = useRecommendations(steamId)
  const results = query.data

  return (
    <>
      <div className="discovery-content recommendations-content">
        <div className="page-heading">
          <span className="small-label">Recommendations</span>
          <h1>Recommended for you</h1>
          <p>Suggestions informed by your stored Steam library and preferences.</p>
        </div>
        <section
          className="results-section"
          aria-labelledby="recommendations-heading"
          aria-busy={query.isFetching}
        >
          <div className="section-heading results-heading recommendations-heading">
            <div>
              <h2 id="recommendations-heading">Your suggestions</h2>
              {results && (
                <span role="status">
                  {results.games.length} {results.games.length === 1 ? 'game' : 'games'}{' '}
                  returned
                </span>
              )}
            </div>
            <button
              className="refresh-button"
              type="button"
              disabled={query.isFetching}
              onClick={() => {
                void query.refetch()
              }}
            >
              <RefreshCw size={14} aria-hidden="true" /> Refresh
            </button>
          </div>
          {results && query.isFetching && (
            <p className="recommendation-context" role="status">Refreshing recommendations…</p>
          )}
          {results && query.isError && !query.isFetching && (
            <p className="recommendation-context" role="alert">
              Could not refresh recommendations. Showing the last results. Select Refresh to retry.
            </p>
          )}
          {!results && (query.isFetching || query.isPending) ? (
            <ResultSkeleton label="Loading recommendations" />
          ) : !results && query.isError ? (
            <ErrorState
              title="Recommendations couldn’t be loaded"
              message={errorMessage(query.error, 'recommendation')}
              onRetry={() => {
                void query.refetch()
              }}
            />
          ) : results?.games.length === 0 ? (
            <div className="feedback-state" role="status">
              <Library size={28} aria-hidden="true" />
              <h2>No recommendations available yet</h2>
              <p>
                Your library may not have enough usable stored game data, or no candidates met the
                recommendation requirements. This does not mean the Steam library is empty.
              </p>
            </div>
          ) : (
            results && (
              <>
                <p className="recommendation-context">
                  Informed by stored library ownership, playtime and preferences where available.
                </p>
                <RecommendationGameGrid key={steamId} steamId={steamId} games={results.games} />
                <p className="catalogue-note">
                  Suggestions follow GameRec’s recommendation order and the currently indexed
                  catalogue.
                </p>
              </>
            )
          )}
        </section>
        <footer className="discovery-footer">
          <span>GameRec</span>
          <span>Find something worth playing.</span>
        </footer>
      </div>
    </>
  )
}
