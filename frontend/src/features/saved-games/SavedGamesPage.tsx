import { Link, Navigate, useOutletContext, useSearchParams } from 'react-router-dom'
import { ArrowLeft, ArrowRight, Bookmark } from 'lucide-react'
import type { CurrentUser, SavedGame } from '../../api/types'
import { Artwork } from '../../components/Artwork'
import { ErrorState, ResultSkeleton } from '../../components/States'
import { GameDetailsLink } from '../games/GameDetailsLink'
import { LIBRARY_PAGE_SIZE, readLibraryPage } from '../library/libraryState'
import { SaveGameControl } from './SaveGameControl'
import { SavedStatusContext } from './SavedStatusContext'
import { useSavedGames } from './useSavedGames'

const PAGE_SIZE = LIBRARY_PAGE_SIZE
const formatReleaseDate = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC',
})

function pagePath(page: number) {
  return page > 1 ? `/saved-games?page=${page}` : '/saved-games'
}

function SavedGameRow({ game }: { game: SavedGame }) {
  const title = game.name.trim() || `Steam app ${game.steam_app_id}`
  return (
    <article className="library-game-row">
      <GameDetailsLink appId={game.steam_app_id} className="game-cover-button"
        aria-label={`View details for ${title}`}>
        <Artwork appId={game.steam_app_id} name={title} />
      </GameDetailsLink>
      <div className="library-game-info">
        <h3><GameDetailsLink appId={game.steam_app_id}>{title}</GameDetailsLink></h3>
        <div className="saved-game-metadata">
          {game.genres.length > 0 && <span>{game.genres.join(', ')}</span>}
          {game.release_date && <time dateTime={game.release_date}>
            {formatReleaseDate.format(new Date(`${game.release_date}T00:00:00Z`))}
          </time>}
        </div>
      </div>
      <SaveGameControl appId={game.steam_app_id} title={title} />
    </article>
  )
}

export function SavedGamesPage() {
  const { steamid64: steamId } = useOutletContext<CurrentUser>()
  const [params] = useSearchParams()
  const page = readLibraryPage(params)
  const query = useSavedGames(steamId, PAGE_SIZE, (page - 1) * PAGE_SIZE)
  const data = query.data
  const lastPage = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE_SIZE))

  if (data && page > lastPage) return <Navigate to={pagePath(lastPage)} replace />

  return (
    <div className="discovery-content library-content saved-games-content">
      <div className="page-heading">
        <h1>Saved Games</h1>
        <p>Keep track of games you want to play later.</p>
      </div>
      {query.isError && <ErrorState title="Saved games couldn’t be loaded"
        message="Try refreshing your saved games." onRetry={() => { void query.refetch() }} />}
      {query.isPending && <ResultSkeleton label="Loading saved games" />}
      {data?.total === 0 && (
        <section className="feedback-state">
          <Bookmark size={28} aria-hidden="true" />
          <h2>You haven’t saved any games yet</h2>
          <p>Explore recommendations or search for something new.</p>
          <div className="saved-empty-actions">
            <Link className="button secondary" to="/discover">Explore Discover</Link>
            <Link className="button secondary" to="/recommendations">View recommendations</Link>
          </div>
        </section>
      )}
      {data && data.total > 0 && (
        <section aria-label="Saved games list" aria-busy={query.isFetching}>
          <SavedStatusContext.Provider value={{ steamId, savedIds: new Set(data.games.map((game) => game.steam_app_id)) }}>
            <div className="library-games">
              {data.games.map((game) => <SavedGameRow key={game.steam_app_id} game={game} />)}
            </div>
          </SavedStatusContext.Provider>
          <nav className="library-pagination" aria-label="Saved games pages">
            <span role="status">{data.offset + 1}–{data.offset + data.games.length} of {data.total} games</span>
            <div>
              {page > 1 && <Link className="button secondary" to={pagePath(page - 1)}>
                <ArrowLeft size={14} aria-hidden="true" /> Previous
              </Link>}
              {page < lastPage && <Link className="button secondary" to={pagePath(page + 1)}>
                Next <ArrowRight size={14} aria-hidden="true" />
              </Link>}
            </div>
          </nav>
        </section>
      )}
    </div>
  )
}
