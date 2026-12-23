import { ArrowRight, ArrowUpRight } from 'lucide-react'
import { Link } from 'react-router-dom'
import { Artwork } from '../../components/Artwork'
import { SignInLink } from '../auth/SignInLink'
import { discoverSearchEnabled } from '../discovery/discoverSearchEnabled'
import { GameDetailsLink } from '../games/GameDetailsLink'
import { HomeSearch } from './HomeSearch'
import './home.css'

const featuredGames = [
  { appId: 1091500, name: 'Cyberpunk 2077' },
  { appId: 1086940, name: 'Baldur’s Gate 3' },
  { appId: 2001120, name: 'Split Fiction' },
]
const spotlight = { appId: 292030, name: 'The Witcher 3: Wild Hunt' }

export function GuestHomePage() {
  return (
    <div className="discovery-content guest-home">
      <section className="guest-home-intro" aria-labelledby="guest-home-heading">
        <div className="page-heading">
          <h1 id="guest-home-heading">Find your next game</h1>
          <p>
            {discoverSearchEnabled && 'Describe what you feel like playing. '}
            Sign in for picks based on the games you play on Steam.
          </p>
          <HomeSearch />
          <div className="guest-home-actions">
            {discoverSearchEnabled && (
              <Link className="guest-browse-link" to="/discover">
                Browse games <ArrowRight size={16} aria-hidden="true" />
              </Link>
            )}
            <SignInLink className={`button ${discoverSearchEnabled ? 'secondary' : 'primary'}`} />
          </div>
        </div>
        <GuestGameLink game={spotlight} />
      </section>
      <section className="guest-home-featured" aria-labelledby="featured-games-heading">
        <div className="section-heading">
          <h2 id="featured-games-heading">Featured games</h2>
        </div>
        <ul className="guest-home-games">
          {featuredGames.map((game) => (
            <li key={game.appId}>
              <GuestGameLink game={game} />
            </li>
          ))}
        </ul>
      </section>
    </div>
  )
}

function GuestGameLink({ game }: { game: (typeof featuredGames)[number] }) {
  return (
    <GameDetailsLink className="guest-home-game" appId={game.appId}>
      <div aria-hidden="true"><Artwork {...game} /></div>
      <span>{game.name}<ArrowUpRight size={16} aria-hidden="true" /></span>
    </GameDetailsLink>
  )
}
