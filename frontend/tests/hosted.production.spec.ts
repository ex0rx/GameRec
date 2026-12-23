import { expect, test } from '@playwright/test'
import { mockCurrentUser } from './auth-fixtures'
import { libraryResponse } from './library-fixtures'
import { game, USER_A } from './recommendation-fixtures'

test('hosted Steam sign-in waits for a healthy API before navigating', async ({ page }) => {
  await mockCurrentUser(page, null)
  let attempts = 0
  await page.route('**/api/health', async (route) => {
    expect(route.request().method()).toBe('GET')
    expect(route.request().headers()).not.toHaveProperty('cookie')
    attempts++
    if (attempts === 1) return route.fulfill({ contentType: 'text/html', body: 'Waking up' })
    await route.fulfill({ json: { status: 'ok' } })
  })
  await page.route('**/api/auth/steam/login', (route) => {
    expect(attempts).toBe(2)
    return route.fulfill({ contentType: 'text/plain', body: 'Steam handoff' })
  })
  await page.goto('/discover')
  await page.getByRole('link', { name: 'Sign in with Steam' }).first().click()
  await expect(page.getByText('Getting GameRec ready for Steam sign-in…')).toBeVisible()
  await expect(page).toHaveURL('/api/auth/steam/login')
})

test('hosted library sync sends one write after health succeeds', async ({ page }) => {
  await mockCurrentUser(page, USER_A)
  await page.route('**/api/users/*/library?**', (route) =>
    route.fulfill({ json: libraryResponse([], { syncAllowed: true }) }),
  )
  let healthy = false
  let syncRequests = 0
  await page.route('**/api/health', (route) => {
    healthy = true
    return route.fulfill({ json: { status: 'ok' } })
  })
  await page.route('**/api/users/*/library/sync', (route) => {
    expect(healthy).toBe(true)
    expect(route.request().method()).toBe('POST')
    syncRequests++
    return route.fulfill({ status: 504, json: { detail: { code: 'sync_timeout' } } })
  })
  await page.goto('/library')
  await page.getByRole('button', { name: 'Sync Library', exact: true }).click()
  await expect(page.getByRole('alert')).toContainText('The sync took too long')
  expect(syncRequests).toBe(1)
})

test('hosted explanation discloses processing before sending history', async ({ page }) => {
  await mockCurrentUser(page, USER_A)
  let explanations = 0
  await page.route('**/api/recommendations', (route) =>
    route.fulfill({ json: { total: 1, limit: 20, games: [game] } }),
  )
  await page.route('**/api/recommendations/explanations', (route) => {
    explanations++
    expect(route.request().postDataJSON()).toEqual({ steam_app_id: game.steam_app_id })
    return route.fulfill({ status: 429, json: { detail: 'Explanation service is busy' } })
  })
  await page.route('https://shared.fastly.steamstatic.com/**', (route) => route.abort())
  await page.goto('/recommendations')
  await page.getByRole('button', { name: 'Why this game?', exact: true }).click()
  const drawer = page.getByRole('dialog')
  await expect(drawer).toContainText('playtime and likes to Groq')
  expect(explanations).toBe(0)
  await drawer.getByRole('button', { name: 'Generate explanation' }).click()
  await expect(drawer.getByRole('alert')).toContainText('reached its usage limit')
  expect(explanations).toBe(1)
})
