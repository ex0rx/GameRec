import type { ComponentProps } from 'react'
import { Link } from 'react-router-dom'
import { gamePath } from './gamePath'
import { isPlainNavigation, useGameNavigation } from './useGameNavigation'

type Props = Omit<ComponentProps<typeof Link>, 'to' | 'state'> & { appId: number }

export function GameDetailsLink({ appId, onClick, ...props }: Props) {
  const { openGame } = useGameNavigation()
  return <Link {...props} to={gamePath(appId)} onClick={(event) => {
    onClick?.(event)
    if (!isPlainNavigation(event) || (props.target && props.target !== '_self')) return
    event.preventDefault()
    openGame(appId)
  }} />
}
