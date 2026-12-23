import { Link } from 'react-router-dom'
import type { LibraryFilters } from '../../api/types'
import { myLibraryPath, PLAYTIME_FILTER_HOURS } from './libraryState'
import './libraryFilters.css'

export function LibraryFilterControls({ filters, onChange }: {
  filters: LibraryFilters
  onChange: (filters: LibraryFilters) => void
}) {
  return (
    <div className="library-filter-panel">
      <fieldset className="library-filters">
        <legend className="sr-only">Filter library</legend>
        <div className="library-filter-select">
          <label htmlFor="library-playtime">Lifetime playtime</label>
          <select
            id="library-playtime"
            value={filters.minPlaytimeMinutes ?? ''}
            onChange={(event) => onChange({
              ...filters, minPlaytimeMinutes: Number(event.target.value) || undefined,
            })}
          >
            <option value="">Any playtime</option>
            {PLAYTIME_FILTER_HOURS.map((hours) => (
              <option key={hours} value={hours * 60}>{hours}+ {hours === 1 ? 'hour' : 'hours'}</option>
            ))}
          </select>
        </div>
        <div className="library-filter-select">
          <label htmlFor="library-preference">Preference</label>
          <select
            id="library-preference"
            value={filters.preference ?? ''}
            onChange={(event) => {
              const value = event.target.value
              onChange({ ...filters, preference: value === 'liked' || value === 'disliked' ? value : undefined })
            }}
          >
            <option value="">Any rating</option>
            <option value="liked">Liked</option>
            <option value="disliked">Disliked</option>
          </select>
        </div>
        <div className="library-filter-activity">
          <span aria-hidden="true">Recent activity</span>
          <label className="library-filter-recent">
            <input
              type="checkbox"
              checked={filters.playedRecently === true}
              onChange={(event) => onChange({ ...filters, playedRecently: event.target.checked || undefined })}
            />
            Played in the past 2 weeks
          </label>
        </div>
      </fieldset>
      {(filters.minPlaytimeMinutes || filters.preference || filters.playedRecently) && (
        <Link className="library-filter-clear" to={myLibraryPath()}>Clear filters</Link>
      )}
    </div>
  )
}
