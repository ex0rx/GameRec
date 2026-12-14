import { useCallback, useEffect, useId, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Search, X } from 'lucide-react'
import { useLocation, useNavigate } from 'react-router-dom'
import type { TitleSuggestion } from '../../api/types'
import { Artwork } from '../../components/Artwork'
import { discoverSearchEnabled } from '../discovery/discoverSearchEnabled'
import { useGameNavigation } from '../games/useGameNavigation'
import { readSearchState, searchParams } from '../discovery/searchState'
import { useTitleSuggestions } from './useTitleSuggestions'
import './globalSearch.css'

export function GlobalSearch() {
  const [value, setValue] = useState('')
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(-1)
  const [panelHeight, setPanelHeight] = useState(420)
  const input = useRef<HTMLInputElement>(null)
  const wrapper = useRef<HTMLDivElement>(null)
  const restoreTarget = useRef<HTMLElement | null>(null)
  const suppressFocus = useRef(false)
  const listId = useId()
  const hintId = useId()
  const client = useQueryClient()
  const location = useLocation()
  const navigate = useNavigate()
  const { openGame } = useGameNavigation()
  const titles = useTitleSuggestions(value, open)
  const clean = value.trim()
  const canSubmit = discoverSearchEnabled && clean.length > 0 && clean.length <= 500
  const highlighted = open ? titles.suggestions[active] : undefined

  const dismiss = useCallback((restore: boolean) => {
    setOpen(false)
    setActive(-1)
    void client.cancelQueries({ queryKey: ['title-suggestions'] })
    if (restore) {
      const target = restoreTarget.current?.isConnected ? restoreTarget.current : input.current
      suppressFocus.current = target === input.current && document.activeElement !== target
      target?.focus()
    }
  }, [client])

  useEffect(() => {
    function shortcut(event: globalThis.KeyboardEvent) {
      if (event.defaultPrevented || event.isComposing || event.altKey || event.shiftKey ||
        !(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'k') return
      const target = event.target
      if (document.querySelector('[role="dialog"]')) return
      if (target instanceof HTMLElement && target !== input.current &&
        target.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"])')) return
      event.preventDefault()
      if (document.activeElement !== input.current) {
        restoreTarget.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
        suppressFocus.current = true
        input.current?.focus()
      }
      setActive(-1)
      setOpen(true)
    }
    window.addEventListener('keydown', shortcut)
    return () => window.removeEventListener('keydown', shortcut)
  }, [])

  useEffect(() => {
    if (!open) return
    function outside(event: PointerEvent) {
      if (event.target instanceof Node && !wrapper.current?.contains(event.target)) dismiss(false)
    }
    function measure() {
      const bottom = input.current?.getBoundingClientRect().bottom ?? 0
      const viewport = window.visualViewport
      const available = (viewport ? viewport.height + viewport.offsetTop : window.innerHeight) - bottom - 16
      setPanelHeight(Math.max(96, Math.min(440, available)))
    }
    measure()
    document.addEventListener('pointerdown', outside)
    window.addEventListener('resize', measure)
    window.visualViewport?.addEventListener('resize', measure)
    window.visualViewport?.addEventListener('scroll', measure)
    return () => {
      document.removeEventListener('pointerdown', outside)
      window.removeEventListener('resize', measure)
      window.visualViewport?.removeEventListener('resize', measure)
      window.visualViewport?.removeEventListener('scroll', measure)
    }
  }, [open, dismiss])

  useEffect(() => {
    if (highlighted) document.getElementById(`${listId}-${highlighted.steam_app_id}`)?.scrollIntoView({ block: 'nearest' })
  }, [highlighted, listId])

  function semanticSearch() {
    if (!canSubmit) return
    const state = readSearchState(location.pathname === '/discover'
      ? new URLSearchParams(location.search) : new URLSearchParams())
    const destination = `/discover?${searchParams({ ...state, query: clean })}`
    dismiss(false)
    input.current?.blur()
    if (destination !== `${location.pathname}${location.search}`) void navigate(destination)
  }

  function inspect(game: TitleSuggestion) {
    dismiss(false)
    input.current?.blur()
    openGame(game.steam_app_id)
  }

  function keyboard(event: KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing) return
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      dismiss(true)
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      setOpen(true)
      const count = titles.suggestions.length
      if (count) setActive((previous) => event.key === 'ArrowDown'
        ? (previous + 1) % count : (previous <= 0 ? count - 1 : previous - 1))
    } else if (event.key === 'Enter') {
      event.preventDefault()
      if (highlighted) inspect(highlighted)
      else semanticSearch()
    }
  }

  return (
    <div ref={wrapper} className="global-search" onBlur={(event) => {
      if (!event.currentTarget.contains(event.relatedTarget)) dismiss(false)
    }}>
      <div className="global-search-field">
        <Search size={16} aria-hidden="true" />
        <input ref={input} type="search" role="combobox" aria-label="Global game search"
          placeholder={discoverSearchEnabled
            ? 'Search games or describe what you want to play…' : 'Search by game title…'}
          aria-autocomplete="list" aria-expanded={open} aria-controls={open ? listId : undefined}
          aria-activedescendant={highlighted ? `${listId}-${highlighted.steam_app_id}` : undefined}
          aria-describedby={open ? hintId : undefined}
          autoComplete="off" maxLength={500} value={value}
          onFocus={() => {
            if (suppressFocus.current) { suppressFocus.current = false; return }
            restoreTarget.current = input.current
            setOpen(true)
          }}
          onClick={() => {
            restoreTarget.current = input.current
            setActive(-1)
            setOpen(true)
          }}
          onChange={(event) => { setValue(event.target.value); setActive(-1); setOpen(true) }}
          onKeyDown={keyboard} />
        {open ? <button type="button" className="global-search-close" aria-label="Close search"
          onClick={() => dismiss(true)}><X size={16} aria-hidden="true" /></button>
          : <kbd aria-hidden="true">Ctrl/⌘ K</kbd>}
      </div>
      {open && (
        <div className="global-search-panel" style={{ maxHeight: panelHeight }}>
          <p className="global-search-hint" id={hintId} role="status">
            {!clean ? (discoverSearchEnabled ? 'Find a title, or describe what you want to play.' : 'Enter a game title.')
              : !titles.eligible ? (discoverSearchEnabled ? 'Try a longer title phrase, or search Discover.' : 'Try a longer title phrase.')
                : titles.waiting ? 'Finding titles…'
                  : titles.failed ? (discoverSearchEnabled
                    ? 'Title suggestions are unavailable. You can still search Discover.' : 'Title suggestions are unavailable.')
                    : titles.suggestions.length ? 'Matching titles' : 'No matching titles found.'}
          </p>
          {titles.failed && <button type="button" className="text-button global-search-retry"
            onClick={() => { setActive(-1); void titles.refetch(); input.current?.focus() }}>Retry suggestions</button>}
          <ul id={listId} role="listbox" aria-label="Matching game titles" className="global-search-options">
            {titles.suggestions.map((game, index) => (
              <li key={game.steam_app_id} id={`${listId}-${game.steam_app_id}`} role="option"
                aria-label={game.name} aria-selected={index === active} data-steam-app-id={game.steam_app_id}
                className="global-search-option" onPointerDown={(event) => event.preventDefault()}
                onMouseMove={() => setActive(index)} onClick={() => inspect(game)}>
                <div className="global-search-artwork"><Artwork appId={game.steam_app_id} name={game.name} /></div>
                <span>{game.name}</span><ArrowRight size={14} aria-hidden="true" />
              </li>
            ))}
          </ul>
          {discoverSearchEnabled && <button type="button" className="global-semantic-action" disabled={!canSubmit} onClick={semanticSearch}>
            <Search size={15} aria-hidden="true" />
            <span>{clean ? `Search Discover for “${clean}”` : 'Search Discover'}</span>
            <ArrowRight size={15} aria-hidden="true" />
          </button>}
        </div>
      )}
    </div>
  )
}
