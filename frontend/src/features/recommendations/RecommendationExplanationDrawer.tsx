import { useEffect } from 'react'
import { CircleAlert, MessageSquareText } from 'lucide-react'
import type { RecommendedGame } from '../../api/types'
import { recommendationExplanationErrorMessage } from '../../api/client'
import { hostedDeployment } from '../../api/hosted'
import { GameDetailsDrawer } from '../../components/GameDetailsDrawer'
import { useRecommendationExplanation } from './useRecommendationExplanation'

export function RecommendationExplanationDrawer({
  steamId, game, trigger, explainImmediately, open, onClose,
}: {
  steamId: string
  game: RecommendedGame
  trigger: HTMLElement
  explainImmediately: boolean
  open: boolean
  onClose: () => void
}) {
  const explanation = useRecommendationExplanation(steamId, game.steam_app_id)
  const { request } = explanation
  // The drawer is keyed to a selection. A deferred effect avoids StrictMode replay
  // issuing a request before the user-selected drawer has actually mounted.
  useEffect(() => {
    if (hostedDeployment || !open || !explainImmediately) return
    const timer = window.setTimeout(request, 0)
    return () => window.clearTimeout(timer)
  }, [open, explainImmediately, request])

  return (
    <GameDetailsDrawer game={game} trigger={trigger} onClose={onClose} open={open}
      description="Explore how this suggestion relates to your stored gaming history.">
      <section className="explanation-section" aria-labelledby="recommendation-explanation-heading">
        <h2 id="recommendation-explanation-heading">
          <MessageSquareText size={18} aria-hidden="true" /> Why this game?
        </h2>
        {explanation.isFetching ? (
          <div className="explanation-loading" role="status">
            <span className="loading-dot" aria-hidden="true" />
            <span>Putting the match into words…<small>This can take a moment.</small></span>
          </div>
        ) : explanation.isError ? (
          <div className="explanation-error" role="alert">
            <CircleAlert size={19} aria-hidden="true" />
            <p>{recommendationExplanationErrorMessage(explanation.error)}</p>
            <button className="button secondary" onClick={request}>Try again</button>
          </div>
        ) : explanation.data ? (
          <div className="explanation-output" aria-live="polite">
            <p>{explanation.data.explanation}</p>
            {explanation.data.matching_features.length > 0 && <>
              <h3>Matching features</h3>
              <ul>{explanation.data.matching_features.map((feature, index) =>
                <li key={`${index}-${feature}`}>{feature}</li>)}</ul>
            </>}
            {explanation.data.related_games.length > 0 && <>
              <h3>Related games</h3>
              <ul>{explanation.data.related_games.map((related) =>
                <li key={related.steam_app_id}>
                  {related.name?.trim() || `Steam app ${related.steam_app_id}`}
                </li>)}</ul>
            </>}
          </div>
        ) : (
          <div className="explanation-intro">
            <p>Get a short explanation informed by relevant games in your stored history.</p>
            {hostedDeployment && (
              <p>Generating an explanation sends selected game details, playtime and likes to Groq.</p>
            )}
            <button className="button primary" onClick={request}>Generate explanation</button>
          </div>
        )}
        <p className="explanation-caption">
          AI-generated comparisons can be imperfect and do not identify the exact cause of a ranking.
        </p>
      </section>
    </GameDetailsDrawer>
  )
}
