import { useLocation } from 'react-router-dom'
import { GlobalSearch } from '../features/global-search/GlobalSearch'

export function ShellHeader() {
  const { pathname, key } = useLocation()
  const section = pathname === '/' ? 'Home'
    : pathname === '/discover' ? 'Discover'
      : pathname.startsWith('/library') ? 'Library'
        : pathname === '/recommendations' ? 'Recommendations'
          : pathname === '/saved-games' ? 'Saved Games'
            : pathname.startsWith('/games/') ? 'Game details' : null
  return (
    <header className="page-header global-page-header">
      <div className="breadcrumb">GameRec{section && <><span>/</span>{section}</>}</div>
      <GlobalSearch key={key} />
    </header>
  )
}
