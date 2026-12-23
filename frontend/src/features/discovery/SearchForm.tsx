import { useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { ArrowRight, ChevronDown, Plus, SlidersHorizontal } from 'lucide-react'
import { Artwork } from '../../components/Artwork'
import {
  categorySuggestions,
  clearSearchFilters,
  describeSearchFilters,
  examples,
  genreSuggestions,
  searchParams,
  splitSearchTerms,
  validateSearch,
} from './searchState'
import type { SearchError, SearchState } from './searchState'

interface Props {
  initialState: SearchState
  onSearch: (state: SearchState) => void
  busy: boolean
  initialError: SearchError | null
}

interface SuggestedTermsProps {
  label: string
  suggestions: string[]
  value: string
  onChange: (value: string) => void
}

function SuggestedTerms({ label, suggestions, value, onChange }: SuggestedTermsProps) {
  const terms = splitSearchTerms(value)

  return (
    <div className="filter-suggestions" role="group" aria-label={label}>
      {suggestions.map((suggestion) => {
        const selected = terms.some((term) => term.toLowerCase() === suggestion.toLowerCase())
        return (
          <button
            key={suggestion}
            type="button"
            aria-pressed={selected}
            onClick={() => {
              const next = selected
                ? terms.filter((term) => term.toLowerCase() !== suggestion.toLowerCase())
                : [...terms, suggestion]
              onChange(next.join(', '))
            }}
          >
            {suggestion}
          </button>
        )
      })}
    </div>
  )
}

export function SearchForm({ initialState, onSearch, busy, initialError }: Props) {
  const [draft, setDraft] = useState(initialState)
  const [error, setError] = useState(initialError)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const filtersRef = useRef<HTMLDetailsElement>(null)
  const filtersChanged = describeSearchFilters(draft).length > 0
  const queryError = error?.field === 'query'

  function update(key: keyof SearchState, value: string) {
    setDraft((previous) => ({ ...previous, [key]: value }))
    setError(null)
  }

  function fieldAttributes(field: keyof SearchState, hint?: string) {
    const invalid = error?.field === field
    return {
      name: field,
      'aria-invalid': invalid || undefined,
      'aria-describedby': [hint, invalid ? `discover-${field}-error` : undefined].filter(Boolean).join(' ') || undefined,
    }
  }

  function fieldError(field: keyof SearchState) {
    if (error?.field !== field) return null
    return <p id={`discover-${field}-error`} role="alert" className="form-error">{error.message}</p>
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const invalid = validateSearch(draft)
    setError(invalid)
    if (!invalid) {
      onSearch(draft)
      return
    }
    if (invalid.field !== 'query' && filtersRef.current) filtersRef.current.open = true
    const field = event.currentTarget.elements.namedItem(invalid.field)
    if (field instanceof HTMLElement) field.focus()
  }

  return (
    <>
      <form className="search-form" onSubmit={submit} noValidate>
        <label htmlFor="game-query" className="search-label">
          What would you like to play?
        </label>
        <div className={`search-box${queryError ? ' has-error' : ''}`}>
          <textarea
            {...fieldAttributes('query', 'query-help')}
            ref={inputRef}
            id="game-query"
            rows={2}
            value={draft.query}
            maxLength={500}
            placeholder="A co-op game with a world to explore…"
            onChange={(event) => update('query', event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault()
                event.currentTarget.form?.requestSubmit()
              }
            }}
          />
          <button
            className="button primary search-submit"
            type="submit"
            disabled={busy && searchParams(draft).toString() === searchParams(initialState).toString()}
          >
            Search <ArrowRight size={17} aria-hidden="true" />
          </button>
        </div>
        <p id="query-help" className="search-hint">Start with a setting, a game mechanic, or a mood.</p>
        {fieldError('query')}
        <details className="filters" ref={filtersRef} open={initialError && initialError.field !== 'query' ? true : undefined}>
          <summary>
            <SlidersHorizontal size={16} aria-hidden="true" />
            <span>Filters</span>
            <ChevronDown size={15} className="filter-chevron" aria-hidden="true" />
          </summary>
          <div className="filters-content">
            <div className="filter-fields">
              <div className="filter-field filter-field-terms">
                <label htmlFor="discover-genres">Genres</label>
                <input
                  {...fieldAttributes('genres', 'genres-help')}
                  id="discover-genres"
                  value={draft.genres}
                  onChange={(event) => update('genres', event.target.value)}
                  placeholder="Action, RPG"
                />
                <p id="genres-help" className="filter-help">Select a genre below or type names separated by commas.</p>
                <SuggestedTerms
                  label="Suggested genres"
                  suggestions={genreSuggestions}
                  value={draft.genres}
                  onChange={(value) => update('genres', value)}
                />
              </div>
              <div className="filter-field filter-field-terms">
                <label htmlFor="discover-categories">Categories</label>
                <input
                  {...fieldAttributes('categories', 'categories-help')}
                  id="discover-categories"
                  value={draft.categories}
                  onChange={(event) => update('categories', event.target.value)}
                  placeholder="Co-op, Single-player"
                />
                <p id="categories-help" className="filter-help">Select a Steam feature below or type names separated by commas.</p>
                <SuggestedTerms
                  label="Suggested Steam features"
                  suggestions={categorySuggestions}
                  value={draft.categories}
                  onChange={(value) => update('categories', value)}
                />
              </div>
              <div className="filter-field">
                <label htmlFor="discover-from">Released from</label>
                <input
                  {...fieldAttributes('release_year_from')}
                  id="discover-from"
                  type="number"
                  min="1"
                  max="9999"
                  step="1"
                  value={draft.release_year_from}
                  placeholder="Any year"
                  onChange={(event) => update('release_year_from', event.target.value)}
                />
                {fieldError('release_year_from')}
              </div>
              <div className="filter-field">
                <label htmlFor="discover-through">Released through</label>
                <input
                  {...fieldAttributes('release_year_to')}
                  id="discover-through"
                  type="number"
                  min="1"
                  max="9999"
                  step="1"
                  value={draft.release_year_to}
                  placeholder="Any year"
                  onChange={(event) => update('release_year_to', event.target.value)}
                />
                {fieldError('release_year_to')}
              </div>
              <div className="filter-field">
                <label htmlFor="discover-reviews">Minimum reviews</label>
                <input
                  {...fieldAttributes('min_reviews', 'reviews-help')}
                  id="discover-reviews"
                  type="number"
                  min="0"
                  step="1"
                  value={draft.min_reviews}
                  placeholder="100"
                  onChange={(event) => update('min_reviews', event.target.value)}
                />
                <p id="reviews-help" className="filter-help">Search requires at least 100 reviews.</p>
                {fieldError('min_reviews')}
              </div>
              <div className="filter-field">
                <label htmlFor="discover-limit">Result limit</label>
                <select
                  {...fieldAttributes('limit')}
                  id="discover-limit"
                  value={draft.limit}
                  onChange={(event) => update('limit', event.target.value)}
                >
                  <option value="20">20 games</option>
                  <option value="50">50 games</option>
                  <option value="100">100 games</option>
                </select>
                {fieldError('limit')}
              </div>
            </div>
            <div className="filters-footer">
              <p className="filter-note">
                Matches can include any selected genre and any selected category. Both release years are included.
              </p>
              {filtersChanged && (
                <button
                  type="button"
                  className="text-button"
                  onClick={() => {
                    setDraft(clearSearchFilters)
                    setError(null)
                  }}
                >
                  Reset filter fields
                </button>
              )}
            </div>
          </div>
        </details>
      </form>
      {!initialState.query && (
        <section className="search-start" aria-labelledby="try-heading">
          <div className="section-heading">
            <h2 id="try-heading">Try a search</h2>
          </div>
          <div className="example-list">
            {examples.map((example) => (
              <div className="example-option" key={example.query}>
                <div className="example-art" aria-hidden="true">
                  <Artwork {...example.artwork} />
                </div>
                <button
                  type="button"
                  className="example-query"
                  onClick={() => {
                    update('query', example.query)
                    inputRef.current?.focus()
                  }}
                >
                  <strong>{example.title}</strong>
                  <span className="example-summary">{example.summary}</span>
                  <span className="example-action">
                    <Plus size={16} aria-hidden="true" />
                    <span className="sr-only">Use this prompt</span>
                  </span>
                </button>
              </div>
            ))}
          </div>
        </section>
      )}
    </>
  )
}
