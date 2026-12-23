import { useLocation } from 'react-router-dom'
import { GlobalSearch } from '../features/global-search/GlobalSearch'

export function ShellHeader() {
  const { key } = useLocation()
  return (
    <header className="page-header global-page-header">
      <GlobalSearch key={key} />
    </header>
  )
}
