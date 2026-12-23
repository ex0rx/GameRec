import { useContext, useState } from 'react'
import { Bookmark, BookmarkCheck } from 'lucide-react'
import { SignInLink } from '../auth/SignInLink'
import { SavedStatusContext } from './SavedStatusContext'
import { useSetGameSaved } from './useSavedGames'
import './savedGames.css'

type Props = { appId: number; title: string }

function SignedOutSave({ title }: { title: string }) {
  const [prompt, setPrompt] = useState(false)
  return (
    <div className="saved-game-control">
      <button type="button" className="button secondary saved-game-button" aria-label={`Save ${title}`}
        title={`Save ${title}`} aria-expanded={prompt} onClick={() => setPrompt((shown) => !shown)}>
        <Bookmark size={14} aria-hidden="true" /> <span className="saved-game-label">Save</span>
      </button>
      {prompt && <div className="saved-game-feedback">
        <p>Sign in to save this game.</p>
        <SignInLink />
      </div>}
    </div>
  )
}

function SavedToggle({ appId, title, steamId, saved }: Props & { steamId: string; saved: boolean }) {
  const change = useSetGameSaved(steamId, appId)
  const action = saved ? 'Unsave' : 'Save'
  const Icon = saved ? BookmarkCheck : Bookmark
  return (
    <div className="saved-game-control">
      <button type="button" className="button secondary saved-game-button" aria-label={`${action} ${title}`}
        title={change.pending ? 'Updating saved game…' : `${action} ${title}`}
        aria-pressed={saved} disabled={change.pending} onClick={() => change.save(!saved)}>
        <Icon size={14} aria-hidden="true" />
        <span className="saved-game-label">{change.pending ? 'Updating…' : action}</span>
      </button>
      {change.failed && <div className="saved-game-feedback" role="alert">
        <p>Could not confirm the change.</p>
        <button type="button" className="button secondary" onClick={change.retry}>Retry</button>
      </div>}
    </div>
  )
}

export function SaveGameControl({ appId, title }: Props) {
  const scope = useContext(SavedStatusContext)
  if (!scope) return null
  if (!scope.steamId) return <SignedOutSave title={title} />
  if (scope.savedIds) return <SavedToggle key={scope.steamId} appId={appId} title={title}
    steamId={scope.steamId} saved={scope.savedIds.has(appId)} />
  return <button type="button" className="button secondary saved-game-button" disabled
    aria-label={`Checking saved status for ${title}`}>
    <Bookmark size={14} aria-hidden="true" /> <span className="saved-game-label">Save</span>
  </button>
}

export function SavedStatusFailure() {
  const scope = useContext(SavedStatusContext)
  if (!scope?.unavailable) return null
  return <div className="saved-game-feedback" role="alert">
    <p>Saved status could not be refreshed.</p>
    <button type="button" className="button secondary" onClick={scope.retry}>Retry saved status</button>
  </div>
}
