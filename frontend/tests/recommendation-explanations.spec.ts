import { mockGameDetails } from './game-details-fixtures'
import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'
import { changeCurrentUser, mockCurrentUser } from './auth-fixtures'
import { libraryGames, libraryResponse } from './library-fixtures'
import { game, USER_A, USER_B } from './recommendation-fixtures'

const explanationRoute = '**/api/recommendations/explanations'
const games = [game, { ...game, steam_app_id: 30, name: null }]
const explanation = (text = 'Its exploration may appeal alongside your liked adventure.', appId = 20) => ({
  steam_app_id: appId,
  game_name: appId === 20 ? game.name : null,
  explanation: text,
  matching_features: ['Exploration'],
  related_games: [{ steam_app_id: 40, name: 'A stored adventure' }],
})
const explain = (page: Page, index = 0) =>
  page.getByRole('button', { name: 'Why this game?', exact: true }).nth(index)

function deferred() {
  let release!: () => void
  const held = new Promise<void>((resolve) => { release = resolve })
  return { held, release: () => release() }
}

test.beforeEach(async ({ page }) => {
  await mockGameDetails(page, Object.fromEntries(games.map((entry) => [entry.steam_app_id, entry.name ?? `Steam app ${entry.steam_app_id}`])))
  await mockCurrentUser(page, USER_A)
  await page.route('**/api/recommendations', (route) =>
    route.fulfill({ json: { total: games.length, limit: 20, games } }),
  )
  await page.route('https://shared.fastly.steamstatic.com/**', (route) => route.abort())
})

test('inspection is inference-free; explicit explanation sends only the game ID and credentials', async ({ page }) => {
  const requests: unknown[] = []
  await page.addInitScript(() => {
    const original = window.fetch
    window.fetch = (input, init) => {
      if (String(input).endsWith('/recommendations/explanations'))
        sessionStorage.setItem('test-explanation-credentials', String(init?.credentials))
      return original(input, init)
    }
  })
  await page.route(explanationRoute, (route) => {
    expect(route.request().method()).toBe('POST')
    requests.push(route.request().postDataJSON())
    return route.fulfill({ json: explanation() })
  })
  await page.goto('/recommendations')
  await expect(page.getByRole('article')).toHaveCount(2)
  expect(requests).toEqual([])
  await page.getByRole('link', { name: /^View details for/ }).first().click()
  await expect(page).toHaveURL('/games/20')
  expect(requests).toEqual([])
  await page.goBack()
  await explain(page).click()
  await expect(page.getByText(explanation().explanation, { exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Matching features' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Related games' })).toBeVisible()
  await expect(page.getByRole('dialog')).toContainText('A stored adventure')
  expect(requests).toEqual([{ steam_app_id: 20 }])
  expect(await page.evaluate(() => sessionStorage.getItem('test-explanation-credentials'))).toBe('include')
  await page.keyboard.press('Escape')
  await explain(page).click()
  await expect(page.getByText(explanation().explanation, { exact: true })).toBeVisible()
  expect(requests).toHaveLength(1)
  await page.keyboard.press('Escape')
  await expect(page.locator('.result-position')).toHaveText(['01', '02'])
})

test('loading prevents duplicate generation and an empty related-game list stays empty', async ({ page }) => {
  const pending = deferred()
  let calls = 0
  await page.route(explanationRoute, async (route) => {
    calls++
    await pending.held
    await route.fulfill({ json: { ...explanation('A general explanation based on this game.'), related_games: [] } })
  })
  await page.goto('/recommendations')
  await explain(page).click()
  await expect(page.getByRole('dialog')).toContainText(/moment|explanation|words/i)
  await expect.poll(() => calls).toBe(1)
  await expect(page.getByRole('dialog').getByRole('button', { name: /Generate explanation|Try again/ })).toHaveCount(0)
  await page.keyboard.press('Escape')
  await explain(page).click()
  expect(calls).toBe(1)
  pending.release()
  await expect(page.getByText('A general explanation based on this game.', { exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Related games' })).toHaveCount(0)
  expect(calls).toBe(1)
})

for (const status of [403, 404, 422, 502, 503, 504, 0]) {
  test(`explanation failure ${status} keeps recommendations and retries only explicitly`, async ({ page }) => {
    let calls = 0
    await page.route(explanationRoute, (route) => {
      calls++
      if (calls > 1) return route.fulfill({ json: explanation('Recovered explanation.') })
      return status === 0
        ? route.abort()
        : route.fulfill({ status, json: { detail: { code: status === 403 ? 'csrf_failed' : 'synthetic_failure' } } })
    })
    await page.goto('/recommendations')
    await explain(page).click()
    await expect(page.getByRole('dialog').getByRole('alert')).toBeVisible()
    if (status === 403) await expect(page.getByRole('dialog')).toContainText(/origin|refresh/i)
    expect(calls).toBe(1)
    await page.getByRole('button', { name: 'Try again', exact: true }).click()
    await expect(page.getByText('Recovered explanation.', { exact: true })).toBeVisible()
    expect(calls).toBe(2)
    await page.keyboard.press('Escape')
    await expect(page.getByRole('article')).toHaveCount(2)
    await expect(page.locator('.result-position')).toHaveText(['01', '02'])
  })
}

test('an explanation 401 ends the session without retaining private results', async ({ page }) => {
  await page.route(explanationRoute, (route) =>
    route.fulfill({ status: 401, json: { detail: { code: 'authentication_required' } } }),
  )
  await page.goto('/recommendations')
  await explain(page).click()
  await expect(page.getByRole('heading', { name: /sign in/i })).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByRole('article')).toHaveCount(0)
})

test('an earlier game response never appears in the newly selected drawer', async ({ page }) => {
  const pending = deferred()
  let earlierFinished = false
  await page.route(explanationRoute, async (route) => {
    if (route.request().postDataJSON().steam_app_id === 20) {
      await pending.held
      await route.fulfill({ json: explanation('Earlier game only.') })
      earlierFinished = true
    } else await route.fulfill({ json: explanation('Current game only.', 30) })
  })
  await page.goto('/recommendations')
  await explain(page).click()
  await page.keyboard.press('Escape')
  await explain(page, 1).click()
  await expect(page.getByRole('dialog')).toContainText('Current game only.')
  pending.release()
  await expect.poll(() => earlierFinished).toBe(true)
  await expect(page.getByRole('dialog')).not.toContainText('Earlier game only.')
  await expect(page.getByRole('dialog').getByRole('heading', { name: 'Steam app 30' })).toBeVisible()
})

for (const lateStatus of [200, 401]) {
  test(`late account-A ${lateStatus} cannot alter account B or survive A→B→A`, async ({ page }) => {
    const session = await mockCurrentUser(page, USER_A)
    const pending = deferred()
    let calls = 0
    let earlierFinished = false
    await page.route(explanationRoute, async (route) => {
      calls++
      if (calls === 1) {
        await pending.held
        await route.fulfill({ status: lateStatus, json: lateStatus === 200 ? explanation('Obsolete account A.') : { detail: { code: 'authentication_required' } } })
        earlierFinished = true
      } else await route.fulfill({ json: explanation(`Current explanation ${calls}.`) })
    })
    await page.goto('/recommendations')
    await explain(page).click()
    await expect.poll(() => calls).toBe(1)
    await changeCurrentUser(page, session, USER_B)
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await expect(page.getByRole('article')).toHaveCount(2)
    pending.release()
    await expect.poll(() => earlierFinished).toBe(true)
    await expect(page.getByText('Signed in with Steam', { exact: true })).toBeVisible()
    await explain(page).click()
    await expect(page.getByRole('dialog')).toContainText('Current explanation 2.')
    await page.keyboard.press('Escape')
    await changeCurrentUser(page, session, USER_A)
    await expect(page.getByRole('article')).toHaveCount(2)
    await explain(page).click()
    await expect(page.getByRole('dialog')).toContainText('Current explanation 3.')
    await expect(page.getByRole('dialog')).not.toContainText('Obsolete account A.')
  })
}

test('logout clears a saved explanation before signing back into the same account', async ({ page }) => {
  const session = await mockCurrentUser(page, USER_A)
  let calls = 0
  await page.route(explanationRoute, (route) => {
    calls++
    return route.fulfill({ json: explanation(`Generation ${calls}.`) })
  })
  await page.route('**/api/auth/logout', (route) => {
    session.steamId = null
    return route.fulfill({ status: 204 })
  })
  await page.goto('/recommendations')
  await explain(page).click()
  await expect(page.getByRole('dialog')).toContainText('Generation 1.')
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: 'Sign out', exact: true }).click()
  await expect(page).toHaveURL('/discover')
  await changeCurrentUser(page, session, USER_A)
  await page.getByRole('link', { name: 'Recommendations', exact: true }).click()
  await explain(page).click()
  await expect(page.getByRole('dialog')).toContainText('Generation 2.')
  expect(calls).toBe(2)
})

for (const operation of ['preference', 'sync'] as const) {
  for (const inFlight of [false, true]) {
    test(`${operation} completion clears ${inFlight ? 'pending' : 'saved'} explanations without automatic regeneration`, async ({ page }) => {
      let calls = 0
      let updated = false
      const pending = deferred()
      let earlierFinished = false
      await page.route(explanationRoute, async (route) => {
        calls++
        const version = calls
        if (inFlight && version === 1) await pending.held
        await route.fulfill({ json: explanation(`History version ${version}.`) })
        if (version === 1) earlierFinished = true
      })
      await page.route('**/api/users/*/library?**', (route) => route.fulfill({
        json: libraryResponse(
          libraryGames.map((entry) => ({ ...entry, preference: updated ? 'liked' : null })),
          { syncAllowed: true, preferencesAllowed: true },
        ),
      }))
      await page.route('**/api/users/*/preferences/40', (route) => {
        updated = true
        return route.fulfill({ json: {
          steamid64: USER_A, steam_app_id: 40, preference: 'liked',
          preference_last_updated_at: '2026-11-15T00:00:00Z',
        } })
      })
      await page.route('**/api/users/*/library/sync', (route) => {
        updated = true
        return route.fulfill({ json: {
          steamid64: USER_A, status: 'completed', processed_games: 3, total_games: 3,
          library_last_synced_at: '2026-11-15T00:00:00Z', metadata_enrichment: 'complete',
        } })
      })
      await page.goto('/recommendations')
      await explain(page).click()
      if (inFlight) await expect.poll(() => calls).toBe(1)
      else await expect(page.getByRole('dialog')).toContainText('History version 1.')
      await page.keyboard.press('Escape')
      await page.getByRole('link', { name: 'Library', exact: true }).click()
      if (operation === 'preference') {
        await page.locator('[data-steam-app-id="40"]').getByRole('button', { name: /^Like / }).click()
        await expect(page.getByText(/Preference saved\./)).toBeVisible()
      } else {
        await page.getByRole('button', { name: 'Sync Library', exact: true }).click()
        await expect(page.getByText(/Library synced\./)).toBeVisible()
      }
      expect(calls).toBe(1)
      await page.getByRole('link', { name: 'Recommendations', exact: true }).click()
      await expect(page.getByText('History version 1.')).toHaveCount(0)
      expect(calls).toBe(1)
      await explain(page).click()
      await expect(page.getByRole('dialog')).toContainText('History version 2.')
      expect(calls).toBe(2)
      pending.release()
      await expect.poll(() => earlierFinished).toBe(true)
      await expect(page.getByRole('dialog')).not.toContainText('History version 1.')
    })
  }
}

for (const width of [320, 390, 768, 1440]) {
  test(`explanation layout, keyboard and reduced motion at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 1000 })
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await page.route('**/api/recommendations', (route) => route.fulfill({ json: {
      total: 1, limit: 20,
      games: [{ ...game, name: 'A lengthy recommendation title with an extra chapter and an unusually long subtitle' }],
    } }))
    await page.route(explanationRoute, (route) => route.fulfill({ json: explanation() }))
    await page.goto('/recommendations')
    const trigger = explain(page)
    await trigger.focus()
    await page.keyboard.press('Enter')
    await expect(page.getByRole('dialog')).toContainText(explanation().explanation)
    await expect(page.getByRole('button', { name: 'Close game details' })).toBeFocused()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    if (width === 390 || width === 1440) {
      await page.screenshot({
        path: `live-results/personalised-explanations/${width === 390 ? 'mobile' : 'desktop'}-explanation.png`,
        animations: 'disabled',
      })
    }
    await page.keyboard.press('Escape')
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await expect(trigger).toBeFocused()
  })
}
