import { ArrowUpRight, MessageSquareText } from 'lucide-react'
import { SaveGameControl } from '../features/saved-games/SaveGameControl'
import { Artwork } from './Artwork'
import { GameDetailsLink } from '../features/games/GameDetailsLink'

export interface CardGame {
  steam_app_id: number
  name: string | null
}

interface Props {
  game: CardGame
  position: number
  onExplain?: (trigger: HTMLElement) => void
}

export function GameCard({ game, position, onExplain }: Props) {
  const title = game.name?.trim() || `Steam app ${game.steam_app_id}`
  return (
    <article className="game-card">
      <GameDetailsLink
        className="game-cover-button"
        appId={game.steam_app_id}
        aria-label={`View details for ${title}`}
      >
        <Artwork appId={game.steam_app_id} name={title} />
        <span className="cover-inspect" aria-hidden="true">
          View details <ArrowUpRight size={16} />
        </span>
      </GameDetailsLink>
      <div className="game-info">
        <div className="game-title-row">
          <span className="result-position">{String(position).padStart(2, '0')}</span>
          <h3>
            <GameDetailsLink appId={game.steam_app_id}>{title}</GameDetailsLink>
          </h3>
          <SaveGameControl appId={game.steam_app_id} title={title} />
        </div>
        <div className="game-actions">
          {onExplain ? (
            <button className="explain-link" onClick={(event) => onExplain(event.currentTarget)}>
              <MessageSquareText size={14} aria-hidden="true" /> Why this game?
            </button>
          ) : (
            <GameDetailsLink className="explain-link" appId={game.steam_app_id}>
              View details
            </GameDetailsLink>
          )}
          <a
            href={`https://store.steampowered.com/app/${game.steam_app_id}/`}
            target="_blank"
            rel="noreferrer"
            aria-label={`View ${title} on Steam`}
          >
            <ArrowUpRight size={17} aria-hidden="true" />
          </a>
        </div>
      </div>
    </article>
  )
}
