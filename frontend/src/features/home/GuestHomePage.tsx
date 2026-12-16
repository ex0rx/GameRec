import { ArrowRight, ArrowUpRight } from 'lucide-react'
import { Link } from 'react-router-dom'
import { Artwork } from '../../components/Artwork'
import { SignInLink } from '../auth/SignInLink'
import { discoverSearchEnabled } from '../discovery/discoverSearchEnabled'
import { GameDetailsLink } from '../games/GameDetailsLink'
import './home.css'

const featuredGames = [
  { appId: 292030, name: 'The Witcher 3: Wild Hunt' },
  { appId: 1091500, name: 'Cyberpunk 2077' },
  { appId: 2001120, name: 'Split Fiction' },
]

export function GuestHomePage() {
  return (
    <div className="discovery-content guest-home">
      <div className="page-heading guest-home-intro">
        <h1>Find your next game</h1>
        <p>Explore the Steam catalogue and sign in for recommendations based on the games you play.</p>
        <div className="guest-home-actions">
          {discoverSearchEnabled && (
            <Link className="button primary" to="/discover">
              Browse games <ArrowRight size={16} aria-hidden="true" />
            </Link>
          )}
          <SignInLink className={`button ${discoverSearchEnabled ? 'secondary' : 'primary'}`} />
        </div>
      </div>
      <section className="guest-home-featured" aria-labelledby="featured-games-heading">
        <div className="section-heading">
          <h2 id="featured-games-heading">Featured games</h2>
        </div>
        <ul className="guest-home-games">
          {featuredGames.map((game) => (
            <li key={game.appId}>
              <GameDetailsLink className="guest-home-game" appId={game.appId}>
                <div aria-hidden="true"><Artwork {...game} /></div>
                <span>{game.name}<ArrowUpRight size={16} aria-hidden="true" /></span>
              </GameDetailsLink>
            </li>
          ))}
        </ul>
      </section>
    </div>
  )
}
