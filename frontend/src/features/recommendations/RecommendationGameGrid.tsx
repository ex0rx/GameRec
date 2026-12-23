import { useState } from 'react'
import type { RecommendedGame } from '../../api/types'
import { SavedStatusFailure } from '../saved-games/SaveGameControl'
import { SavedStatusScope } from '../saved-games/SavedStatusScope'
import { GameCard } from '../../components/GameCard'
import { RecommendationExplanationDrawer } from './RecommendationExplanationDrawer'

export function RecommendationGameGrid({
  steamId, games, showPreviewFacts = false,
}: {
  steamId: string
  games: RecommendedGame[]
  showPreviewFacts?: boolean
}) {
  const [selection, setSelection] = useState<{
    game: RecommendedGame
    trigger: HTMLElement
    explainImmediately: boolean
    open: boolean
  } | null>(null)

  return (
    <>
      <SavedStatusScope gameIds={games.map((game) => game.steam_app_id)}>
        <SavedStatusFailure />
        <div className="game-grid">
          {games.map((game, index) => (
            <GameCard
              key={game.steam_app_id}
              game={game}
              position={index + 1}
              showRank={index < 3}
              showPreviewFacts={showPreviewFacts && index < 3}
              onExplain={(trigger) => setSelection({ game, trigger, explainImmediately: true, open: true })}
            />
          ))}
        </div>
      </SavedStatusScope>
      {selection && (
        <RecommendationExplanationDrawer
          key={`${steamId}-${selection.game.steam_app_id}`}
          steamId={steamId}
          game={selection.game}
          explainImmediately={selection.explainImmediately}
          open={selection.open}
          trigger={selection.trigger}
          onClose={() => setSelection((previous) => previous && { ...previous, open: false })}
        />
      )}
    </>
  )
}
