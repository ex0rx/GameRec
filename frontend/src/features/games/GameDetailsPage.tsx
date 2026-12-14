import { useEffect, useRef } from 'react'
import { useIsMutating } from '@tanstack/react-query'
import { ArrowLeft, ArrowUpRight, CircleAlert } from 'lucide-react'
import { Link, Navigate, useLocation, useParams } from 'react-router-dom'
import { ApiError } from '../../api/client'
import { Artwork } from '../../components/Artwork'
import { useCurrentUser } from '../auth/useCurrentUser'
import { GamePreferenceControls } from '../library/GamePreferenceControls'
import { formatPlaytime } from '../library/playtime'
import { preferenceLabel } from '../library/preference'
import { gamePath, parseSteamAppId } from './gamePath'
import { useGameDetails, useGameLibraryContext } from './useGameDetails'
import { SaveGameControl, SavedStatusFailure } from '../saved-games/SaveGameControl'
import { SavedStatusScope } from '../saved-games/SavedStatusScope'
import { useGameNavigation } from './useGameNavigation'
import './gameDetails.css'

const releaseFormat = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC',
})
const reviewFormat = new Intl.NumberFormat('en-GB')

function BackToSource() {
  const { returnPath, returnLabel, returnToSource } = useGameNavigation()
  return (
    <Link className="game-details-back" to={returnPath} onClick={returnToSource}>
      <ArrowLeft size={15} aria-hidden="true" /> Back to {returnLabel}
    </Link>
  )
}

function GameNotFound() {
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => { heading.current?.focus() }, [])
  return (
    <div className="discovery-content game-details-content">
      <BackToSource />
      <section className="feedback-state game-details-message">
        <h1 ref={heading} tabIndex={-1}>Game not found</h1>
        <p>This game is not available in the stored catalogue.</p>
      </section>
    </div>
  )
}

function DetailsSkeleton() {
  return (
    <div className="game-details-skeleton" role="status" aria-label="Loading game details">
      <span className="sr-only">Loading game details…</span>
      <div className="game-details-hero" aria-hidden="true">
        <div className="artwork skeleton" />
        <div className="game-details-skeleton-copy">
          <div className="skeleton-line skeleton" />
          <div className="skeleton-line skeleton" />
          <div className="skeleton-short skeleton" />
        </div>
      </div>
    </div>
  )
}

function GameDetailsFailure({ onRetry }: { onRetry: () => void }) {
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => { heading.current?.focus() }, [])
  return (
    <section className="feedback-state error-state game-details-message" role="alert">
      <CircleAlert size={24} aria-hidden="true" />
      <h1 ref={heading} tabIndex={-1}>Game details couldn’t be loaded</h1>
      <p>The catalogue is temporarily unavailable. Please try again.</p>
      <button className="button secondary" onClick={onRetry}>Try again</button>
    </section>
  )
}

function StoredGameContext({ steamId, appId, title }: { steamId: string; appId: number; title: string }) {
  const context = useGameLibraryContext(steamId, appId)
  const data = context.data
  if (!data && (context.isPending || context.isFetching)) {
    return <p className="game-details-muted" role="status">Loading your library context…</p>
  }
  if (context.isError) {
    return (
      <div className="game-details-context-error" role="alert">
        <p>Your stored library context could not be loaded. Game details are still available.</p>
        <button className="button secondary" onClick={() => { void context.refetch() }}>
          Retry library context
        </button>
      </div>
    )
  }
  if (!data) return null
  if (!data.owned) {
    return (
      <div className="game-details-unowned">
        <p>Not in your stored library</p>
        <Link className="game-details-text-link" to="/library">View Library</Link>
      </div>
    )
  }
  return (
    <>
      <p className="game-details-owned">In your stored library</p>
      {context.isFetching && <p className="game-details-muted" role="status">Refreshing library context…</p>}
      <dl className="game-details-playtime">
        <div><dt>Lifetime playtime</dt><dd>{formatPlaytime(data.playtime_forever_minutes)}</dd></div>
        {data.playtime_2weeks_minutes != null && (
          <div><dt>Past 2 weeks</dt><dd>{formatPlaytime(data.playtime_2weeks_minutes)}</dd></div>
        )}
      </dl>
      {data.preference_writes_allowed ? (
        <GamePreferenceControls key={`${steamId}:${appId}`} steamId={steamId} appId={appId}
          title={title} preference={data.preference} />
      ) : <p className="game-preference-readonly">{preferenceLabel(data.preference)}</p>}
    </>
  )
}

function PersonalGameContext({ appId, title }: { appId: number; title: string }) {
  const currentUser = useCurrentUser()
  const signingOut = useIsMutating({ mutationKey: ['auth-logout'] }) > 0
  if (signingOut) return null
  if (currentUser.isPending || currentUser.isFetching) {
    return <p className="game-details-muted" role="status">Checking your library context…</p>
  }
  if (currentUser.isError) {
    return (
      <section className="game-details-library" aria-label="Your library context">
        <p className="game-details-muted">Your Steam session could not be checked. Public game details are still available.</p>
        <button className="button secondary" onClick={() => { void currentUser.refetch() }}>Retry library context</button>
      </section>
    )
  }
  if (!currentUser.data) return null
  return (
    <section className="game-details-library" aria-labelledby="game-library-heading">
      <h2 id="game-library-heading">Your library context</h2>
      <StoredGameContext key={`${currentUser.data.steamid64}:${appId}`}
        steamId={currentUser.data.steamid64} appId={appId} title={title} />
    </section>
  )
}

function GameDetailsContent({ appId }: { appId: number }) {
  const query = useGameDetails(appId)
  const heading = useRef<HTMLHeadingElement>(null)
  const focused = useRef(false)
  const data = query.data
  useEffect(() => {
    if (data && !focused.current) {
      heading.current?.focus({ preventScroll: true })
      focused.current = true
    }
  }, [data])
  if (!data && query.isError && query.error instanceof ApiError && query.error.status === 404) {
    return <GameNotFound />
  }
  const title = data?.name.trim() || `Steam app ${appId}`
  const hasInformation = data && (data.developers.length > 0 || data.publishers.length > 0 || data.categories.length > 0)
  return (
    <div className="discovery-content game-details-content">
      <BackToSource />
      {!data && (query.isPending || query.isFetching) ? <DetailsSkeleton />
        : !data && query.isError ? (
          <GameDetailsFailure onRetry={() => { void query.refetch() }} />
        ) : data && (
          <>
            {query.isError && <div className="game-details-refresh" role="alert">
              <p>These details could not be refreshed. The stored snapshot is shown.</p>
              <button className="button secondary" onClick={() => { void query.refetch() }}>Refresh game details</button>
            </div>}
            <section className="game-details-hero" aria-labelledby="game-title">
              <Artwork key={appId} appId={appId} name={title} />
              <div className="game-details-intro">
                <span className="small-label">Steam catalogue / {appId}</span>
                <h1 id="game-title" ref={heading} tabIndex={-1}>{title}</h1>
                {data.genres.length > 0 && <ul className="game-details-genres" aria-label="Genres">
                  {data.genres.map((genre) => <li key={genre}>{genre}</li>)}
                </ul>}
                {data.release_date && <p className="game-details-muted">
                  Released <time dateTime={data.release_date}>{releaseFormat.format(new Date(`${data.release_date}T00:00:00Z`))}</time>
                </p>}
                {(data.review_score_desc || data.total_reviews != null) && <p className="game-details-reviews">
                  {data.review_score_desc && <span>{data.review_score_desc}</span>}
                  {data.total_reviews != null && data.total_reviews >= 0 && <span>
                    {reviewFormat.format(data.total_reviews)} {data.total_reviews === 1 ? 'review' : 'reviews'}
                  </span>}
                </p>}
                <div className="game-details-actions">
                  <a className="button primary game-details-steam" href={`https://store.steampowered.com/app/${appId}/`}
                    target="_blank" rel="noopener noreferrer">View on Steam <ArrowUpRight size={16} aria-hidden="true" /></a>
                  <SavedStatusScope gameIds={[appId]}>
                    <SaveGameControl appId={appId} title={title} />
                    <SavedStatusFailure />
                  </SavedStatusScope>
                </div>
              </div>
            </section>
            {data.short_description ? (
              <section className="game-details-description" aria-labelledby="game-description-heading">
                <h2 id="game-description-heading">About this game</h2>
                <p>{data.short_description}</p>
              </section>
            ) : <p className="game-details-description game-details-muted">No description is stored for this game.</p>}
            {hasInformation && <section className="game-details-information" aria-labelledby="game-information-heading">
              <h2 id="game-information-heading">Game information</h2>
              <dl>
                {data.developers.length > 0 && <div><dt>Developer</dt><dd>{data.developers.join(', ')}</dd></div>}
                {data.publishers.length > 0 && <div><dt>Publisher</dt><dd>{data.publishers.join(', ')}</dd></div>}
                {data.categories.length > 0 && <div><dt>Categories</dt><dd>{data.categories.join(', ')}</dd></div>}
              </dl>
            </section>}
            <PersonalGameContext appId={appId} title={title} />
            <footer className="discovery-footer"><span>GameRec</span><span>Find something worth playing.</span></footer>
          </>
        )}
    </div>
  )
}

export function GameDetailsPage() {
  const { steamAppId } = useParams()
  const location = useLocation()
  const appId = parseSteamAppId(steamAppId)
  if (appId === null) return <GameNotFound />
  if (steamAppId !== String(appId)) return <Navigate to={gamePath(appId)} state={location.state} replace />
  return <GameDetailsContent key={appId} appId={appId} />
}
