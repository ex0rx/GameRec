import { ArrowUpRight, MessageSquareText } from 'lucide-react'
import { useGameDetails } from '../features/games/useGameDetails'
import { SaveGameControl } from '../features/saved-games/SaveGameControl'
import { Artwork } from './Artwork'
import { GameDetailsLink } from '../features/games/GameDetailsLink'
import './gameCard.css'

export interface CardGame {
  steam_app_id: number
  name: string | null
}

interface Props {
  game: CardGame
  position: number
  showRank?: boolean
  showPreviewFacts?: boolean
  matchedTags?: string[]
  onExplain?: (trigger: HTMLElement) => void
}

function CardPreviewFacts({ appId }: { appId: number }) {
  const { data } = useGameDetails(appId)
  if (!data) return null

  const mode = data.categories.find((category) => /co-op|multi-player|multiplayer/i.test(category))
    ?? data.categories.find((category) => /single-player/i.test(category))
  const facts = [data.genres[0], mode ?? data.release_date?.slice(0, 4)].filter(Boolean)
  return facts.length > 0 ? <p className="catalogue-card-facts">{facts.join(' · ')}</p> : null
}

export function GameCard({ game, position, showRank, showPreviewFacts = false, matchedTags, onExplain }: Props) {
  const title = game.name?.trim() || `Steam app ${game.steam_app_id}`
  return (
    <article className="game-card catalogue-card">
      {showRank && <span className="sr-only">Recommendation rank </span>}
      <span className="result-position sr-only">{String(position).padStart(2, '0')}</span>
      <GameDetailsLink
        className="catalogue-card-link"
        appId={game.steam_app_id}
        aria-label={`View details for ${title}`}
      >
        <div className="catalogue-card-cover">
          <Artwork appId={game.steam_app_id} name={title} />
          {showRank && (
            <span className="recommendation-rank" data-rank={position} aria-hidden="true">
              <svg viewBox="0 0 36 44">
                <path className="rank-ribbon" d="M10 0h16v21H10z" />
                <path className="rank-ribbon-seams" d="M14 0v18m8-18v18" />
                <circle className="rank-medallion-outline" cx="18" cy="28" r="14" />
                <circle className="rank-medallion" cx="18" cy="28" r="12" />
                <text x="18" y="28" textAnchor="middle" dominantBaseline="central">{position}</text>
              </svg>
            </span>
          )}
        </div>
        <div className="game-title-row">
          <h3>{title}</h3>
        </div>
      </GameDetailsLink>
      {!!matchedTags?.length && (
        <p className="catalogue-card-facts">
          <span className="sr-only">Matching game features </span>{matchedTags.join(' · ')}
        </p>
      )}
      {showPreviewFacts && <CardPreviewFacts appId={game.steam_app_id} />}
      <div className="game-actions catalogue-card-actions">
        {onExplain && (
          <button type="button" className="explain-link" onClick={(event) => onExplain(event.currentTarget)}>
            <MessageSquareText size={16} aria-hidden="true" /> Why this game?
          </button>
        )}
        <a
          href={`https://store.steampowered.com/app/${game.steam_app_id}/`}
          target="_blank"
          rel="noreferrer"
          aria-label={`View ${title} on Steam`}
        >
          <ArrowUpRight size={16} aria-hidden="true" /> Steam
        </a>
        <SaveGameControl appId={game.steam_app_id} title={title} />
      </div>
    </article>
  )
}
