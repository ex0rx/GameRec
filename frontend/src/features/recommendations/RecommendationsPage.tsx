import { Link, useOutletContext } from 'react-router-dom'
import { ArrowRight, Library, RefreshCw } from 'lucide-react'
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
    <div className="discovery-content recommendations-content">
      <div className="page-heading">
        <h1>Recommended for you</h1>
        <p>Games to try based on your synced Steam library, playtime and preferences.</p>
      </div>
      <section
        className="results-section"
        aria-labelledby="recommendations-heading"
        aria-busy={query.isFetching}
      >
        <div className="section-heading results-heading recommendations-heading">
          <div>
            <h2 id="recommendations-heading">Your matches</h2>
            {results && (
              <span role="status">
                {results.games.length} {results.games.length === 1 ? 'game' : 'games'}{' '}
                returned
              </span>
            )}
          </div>
          <button
            className="button secondary refresh-button"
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
              Sync your library or rate a game to give GameRec more to work with.
              This does not mean the Steam library is empty.
            </p>
            <Link className="button secondary recommendation-empty-action" to="/library">
              Open your library <ArrowRight size={16} aria-hidden="true" />
            </Link>
          </div>
        ) : (
          results && (
            <RecommendationGameGrid key={steamId} steamId={steamId} games={results.games} showPreviewFacts />
          )
        )}
      </section>
    </div>
  )
}
