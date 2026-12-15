# GameRec frontend refinement

15 December 2026

## Audit priorities

The initial Impeccable critique found that Discover and the header search competed for attention. Mobile users had to pass several layers of controls before seeing a result, and result cards gave them little information to compare games. The review also identified filter recall, validation messages, empty-state recovery, and account status as usability issues.

The updated layout uses larger headings, consistent alignment, and familiar controls to let Steam artwork provide the visual character. The layout and type hierarchy draw on Apple’s design guidance. [Apple’s layout guidance](https://developer.apple.com/design/human-interface-guidelines/layout) · [Apple’s typography guidance](https://developer.apple.com/design/human-interface-guidelines/typography)

## What changed

- **Discover.** The header search advertises title lookup, and the main form invites a description. Illustrated prompts fill the editable input and return focus to it. Filters offer common terms alongside custom values. Validation points to the affected field, applied filters are visible with the results, and clearing filters reruns the same description with the existing result limit.
- **Catalogue cards.** The cover and title share one link. Explanation, Steam, and save actions appear together below it. The first three Discover and recommendation cards show a short metadata line when the existing game details endpoint has enough information. The limit bounds the extra reads for each result set, and React Query reuses cached details.
- **Shared layout.** Discover, recommendations, library, saved games, and game details share the graphite palette, pale blue action colour, typography, and spacing. Mobile navigation uses labels that fit the available width. Account status stays stable during background session checks.
- **Feedback and accessibility.** Loading states show progress text with skeletons. Empty and error states expose a recovery action where available. The review covered keyboard navigation and focus, reduced motion, narrow layouts, long titles, and unavailable cover artwork.

Steam sign-in, library sync, saved games, preference feedback, explanation requests, and search and recommendation ranking continue to use the existing backend and API contracts. No runtime dependency was added. The changes are in the local checkout.

The shared catalogue card title uses its pre-refinement typography again. It uses Inter at weight 550 with 13 px type on desktop, 14 px at widths up to 560 px, and a 1.6 line height. The cover, links, actions, and matched tags use the refined layout. I checked the computed typography and keyboard focus on localhost at 320, 390, and 1440 px.

## Verification

- Chromium visual review at 1440, 820, and 390 px, plus overflow checks at 320 px. The review covered Discover, results, expanded filters, loading, empty and error states, game details, recommendations, library, and saved games.
- All 258 Chromium regression tests passed. The suite used synthetic sessions and controlled API responses. The separate visual review used public Steam artwork.
- ESLint, TypeScript, and a Vite production build with Discover enabled passed. Impeccable’s changed-file detector returned no findings.

From `frontend/`, use the existing package scripts for lint, types, and the build.

```sh
npm run lint
npm run typecheck
VITE_DISCOVER_SEARCH_ENABLED=true npm run build
```

For the mocked browser suite, start a local preview with Discover enabled and point Playwright at its loopback URL. The suite supplies its own API responses.

```sh
VITE_DISCOVER_SEARCH_ENABLED=true API_PROXY_TARGET=http://127.0.0.1:1 \
  npm exec vite -- --host 127.0.0.1 --port 5173

# Run in a second terminal from frontend/.
PLAYWRIGHT_BASE_URL=http://127.0.0.1:5173 npm test
```
