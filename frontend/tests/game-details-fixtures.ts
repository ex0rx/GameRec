import type { Page } from '@playwright/test'

export function details(appId = 20, name = 'Stored adventure') {
  return {
    steam_app_id: appId, name,
    short_description: 'Explore a world together and build your own adventure.',
    genres: ['Adventure', 'RPG'], categories: ['Single-player', 'Co-op'],
    release_date: '2020-12-10', developers: ['Example developer'], publishers: ['Example publisher'],
    review_score_desc: 'Very Positive', total_reviews: 12345,
  }
}

/** Synthetic metadata only. No real catalogue or account is queried. */
export async function mockGameDetails(page: Page, names: Record<number, string> = {}) {
  await page.route(/\/api\/games\/[0-9]+$/, (route) => {
    const id = Number(new URL(route.request().url()).pathname.split('/').at(-1))
    return route.fulfill({ json: details(id, names[id] ?? `Stored game ${id}`) })
  })
  await page.route(/\/api\/users\/[0-9]+\/library\/[0-9]+$/, (route) => {
    const id = Number(new URL(route.request().url()).pathname.split('/').at(-1))
    return route.fulfill({ json: {
      steam_app_id: id, owned: false, playtime_forever_minutes: null,
      playtime_2weeks_minutes: null, preference: null, preference_writes_allowed: false,
    } })
  })
}
