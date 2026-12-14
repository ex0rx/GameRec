import { LogIn } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { steamLoginUrl, waitForHostedApi } from '../../api/client'
import { hostedDeployment } from '../../api/hosted'
import { rememberLoginDestination } from './authNavigation'

export function SignInLink({ className = 'button secondary' }: { className?: string }) {
  const location = useLocation()
  const request = useRef<AbortController | null>(null)
  const [preparing, setPreparing] = useState(false)
  const [failed, setFailed] = useState(false)
  useEffect(() => () => request.current?.abort(), [])

  async function openSteam(pathname: string) {
    if (request.current) return
    const controller = new AbortController()
    request.current = controller
    setPreparing(true)
    setFailed(false)
    try {
      await waitForHostedApi(controller.signal)
      if (controller.signal.aborted) return
      rememberLoginDestination(pathname)
      window.location.assign(steamLoginUrl)
    } catch {
      request.current = null
      if (!controller.signal.aborted) {
        setFailed(true)
        setPreparing(false)
      }
    }
  }

  return (
    <>
      <a
        className={className}
        href={steamLoginUrl}
        aria-disabled={preparing || undefined}
        onClick={(event) => {
          if (event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
            if (hostedDeployment) {
              event.preventDefault()
              void openSteam(location.pathname)
            } else {
              rememberLoginDestination(location.pathname)
            }
          }
        }}
      >
        <LogIn size={14} aria-hidden="true" /> Sign in with Steam
      </a>
      {preparing && <p className="account-message" role="status">Getting GameRec ready for Steam sign-in…</p>}
      {failed && <p className="account-error" role="alert">GameRec is taking longer than expected to start. Try signing in again shortly.</p>}
    </>
  )
}
