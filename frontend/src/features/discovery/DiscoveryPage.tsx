import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { errorMessage, searchGames } from '../../api/client'
import type { SearchGame } from '../../api/types'
import { EmptyState, ErrorState, ResultSkeleton } from '../../components/States'
import { SearchForm } from './SearchForm'
import { SavedStatusFailure } from '../saved-games/SaveGameControl'
import { SavedStatusScope } from '../saved-games/SavedStatusScope'
import { GameCard } from '../../components/GameCard'
import { ExplanationDrawer } from './ExplanationDrawer'
import { clearSearchFilters, describeSearchFilters, readSearchState, searchParams, validateSearch } from './searchState'
import type { SearchState } from './searchState'
import { discoverSearchEnabled } from './discoverSearchEnabled'
import './discovery.css'

interface Selection {
  game: SearchGame
  query: string
  explain: boolean
  trigger: HTMLElement
}

export function DiscoveryPage() {
  if (discoverSearchEnabled) return <DiscoverySearch />

  return (
    <div className="discovery-content discover-page">
      <div className="page-heading">
        <h1>Discover</h1>
        <p>Natural-language search is paused. You can still search by game title above.</p>
      </div>
    </div>
  )
}

function DiscoverySearch() {
  const [params, setParams] = useSearchParams()
  const state = readSearchState(params)
  const submitted = params.has('query')
  const validation = submitted ? validateSearch(state) : null
  const requestParams = searchParams(state)
  const appliedFilters = Array.from(new Set(describeSearchFilters(state)))
  const [selection, setSelection] = useState<Selection | null>(null)
  const results = useQuery({
    queryKey: ['search', requestParams.toString()],
    queryFn: ({ signal }) => searchGames(requestParams, signal),
    enabled: submitted && validation === null,
  })

  function submit(next: SearchState) {
    const nextParams = searchParams(next)
    setSelection(null)
    if (nextParams.toString() === requestParams.toString() && submitted) {
      void results.refetch()
    } else {
      setParams(nextParams)
    }
  }

  const activeSelection =
    selection?.query === state.query.trim() && !results.isFetching ? selection : null
  const clearAppliedFilters = appliedFilters.length ? () => submit(clearSearchFilters(state)) : undefined

  return (
    <>
      <div className={`discovery-content discover-page${submitted ? ' has-search' : ''}`}>
        <div className="page-heading">
          <h1>Discover new games</h1>
          {!submitted && <p>Explore the Steam catalogue in your own words.</p>}
        </div>
        <SearchForm
          key={params.toString()}
          initialState={state}
          initialError={validation}
          onSearch={submit}
          busy={results.isFetching}
        />
        {submitted && !validation && (
          <section
            className="results-section"
            aria-labelledby="results-heading"
            aria-busy={results.isFetching}
          >
            <div className="section-heading results-heading">
              <div>
                <h2 id="results-heading">Search results</h2>
                {results.data && !results.isFetching && (
                  <span role="status">
                    {results.data.games.length} {results.data.games.length === 1 ? 'game' : 'games'}{' '}
                    returned
                  </span>
                )}
              </div>
            </div>
            {appliedFilters.length > 0 && (
              <div className="applied-filters">
                <ul aria-label="Applied filters">
                  {appliedFilters.map((filter) => <li key={filter}>{filter}</li>)}
                </ul>
                {results.data?.games.length !== 0 && (
                  <button className="text-button" type="button" onClick={clearAppliedFilters}>
                    Clear filters and search again
                  </button>
                )}
              </div>
            )}
            {results.isFetching || results.isPending ? (
              <ResultSkeleton />
            ) : results.isError ? (
              <ErrorState
                message={errorMessage(results.error, 'search')}
                onRetry={() => {
                  void results.refetch()
                }}
              />
            ) : results.data && results.data.games.length === 0 ? (
              <EmptyState onClearFilters={clearAppliedFilters} />
            ) : (
              results.data && (
                <SavedStatusScope gameIds={results.data.games.map((game) => game.steam_app_id)}>
                  <SavedStatusFailure />
                  <div className="game-grid">
                    {results.data.games.map((game, index) => (
                      <GameCard
                        key={game.steam_app_id}
                        game={game}
                        position={index + 1}
                        matchedTags={game.matched_tags}
                        showPreviewFacts={index < 3}
                        onExplain={(trigger) =>
                          setSelection({
                            game,
                            query: state.query.trim(),
                            explain: true,
                            trigger,
                          })
                        }
                      />
                    ))}
                  </div>
                  <p className="catalogue-note">
                    Results come from the currently indexed Steam catalogue. Not every Steam game is
                    indexed.
                  </p>
                </SavedStatusScope>
              )
            )}
          </section>
        )}
      </div>
      {activeSelection && (
        <ExplanationDrawer
          key={`${params.toString()}:${activeSelection.game.steam_app_id}`}
          game={activeSelection.game}
          query={activeSelection.query}
          explainImmediately={activeSelection.explain}
          trigger={activeSelection.trigger}
          onClose={() => setSelection(null)}
        />
      )}
    </>
  )
}
