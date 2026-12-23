import type { FormEvent } from 'react'
import { ArrowRight } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { discoverSearchEnabled } from '../discovery/discoverSearchEnabled'
import { readSearchState, searchParams } from '../discovery/searchState'

export function HomeSearch() {
  const navigate = useNavigate()
  if (!discoverSearchEnabled) return null

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new URLSearchParams()
    fields.set('query', String(new FormData(event.currentTarget).get('query') ?? ''))
    void navigate({ pathname: '/discover', search: searchParams(readSearchState(fields)).toString() })
  }

  return (
    <form className="home-search" onSubmit={submit} role="search" aria-label="Discover games">
      <label className="sr-only" htmlFor="home-query">What would you like to play?</label>
      <div className="home-search-field">
        <input
          id="home-query"
          name="query"
          type="text"
          required
          maxLength={500}
          placeholder="A story-rich RPG…"
        />
        <button className="button primary" type="submit">
          Search <ArrowRight size={16} aria-hidden="true" />
        </button>
      </div>
    </form>
  )
}
