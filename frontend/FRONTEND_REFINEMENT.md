# GameRec frontend refinement

## Artwork-led redesign

GameRec uses a near-black green palette with a soft olive gradient, restrained
lime accents, Newsreader headings, and Inter interface text. The shared tokens and
component rules are recorded in [DESIGN.md](../DESIGN.md).

- Home submits natural-language searches through Discover. Guest Home pairs the
  search with featured Steam artwork. Signed-in Home places recommendations
  before the library summary.
- Discover starts with its search form and keeps filters in a separate
  expandable panel. Larger example covers lead the prompt list, with compact
  examples below. Results and recommendations share artwork-led cards.
- Game details pair a larger cover with their primary actions and keep
  descriptions, stored facts, and personal context in separate reading sections.
  Library and Saved Games share cover and title rows.

The baseline passed 262 browser tests. The redesigned frontend passed 264
browser tests plus seven production-preview tests across the standard and
paused Discover builds. A real public search through the local proxy returned
20 results and opened the first game's details. Signed-in browser checks used
synthetic sessions.

Chromium rendered the pages at 320, 390, 820, and 1440 px. The visual pass
covered open filters, explanations, loading, empty results, errors, and the
sign-in gate. It verified two lines of submitted query text, visible focus on
an invalid query, the bundled display font, and absence of horizontal overflow.
Screenshots are under `frontend/live-results/redesign/`. The Impeccable
launcher could not initialise its engine cache, so the review used the skill's
guidance and direct Chromium captures. The independent follow-up review
approved the recaptured layouts after the fixes.

## Earlier refinement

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

## Public Discover and search prompts

16 December 2026

Guests and Steam users share the Discover search page at `/discover`, where
the search form appears first. Discover is enabled by default in both Vite
and Compose. Set
`VITE_DISCOVER_SEARCH_ENABLED=false` to pause the natural-language interface.
The app still requires a Steam session for library, saved games, and
personalised recommendations.

The three original examples remain available. Each new card fills the editable
query and returns keyboard focus to it. Search runs when the user submits.

| New prompt | Query | Examples from the hosted API's first 20 results |
| --- | --- | --- |
| Stories worth playing | `story rich games` | The Witcher 3 (#1), Baldur’s Gate 3 (#2), Red Dead Redemption 2 (#3), Cyberpunk 2077 (#8) |
| Competitive multiplayer | `competitive shooter` | Counter-Strike 2 (#1), Counter-Strike: Source (#2), THE FINALS (#3) |
| Share the story | `well reviewed story-rich co-op campaign` | Split Fiction (#1), It Takes Two (#2), Baldur’s Gate 3 (#3) |

The prompts use the existing search API and review-aware ranking. Current Steam
player counts were sampled to check activity for representative leading games.
They can fluctuate and are separate from ranking. Lower-ranked results can
match fewer parts of a prompt. [Steam player count API](https://partner.steamgames.com/doc/webapi/ISteamUserStats?language=english)

Chromium covered the guest and synthetic Steam-session search flows, and the
explicit pause setting was tested with a production build. Impeccable's visual
review covered 320, 390, 820, and 1440 px. I used direct Chromium screenshots
after the Impeccable launcher could not fetch its runtime.

## Guest Home

Home stays at `/` for signed-out visitors. It introduces GameRec, links to
Discover and Steam sign-in, and features The Witcher 3, Cyberpunk 2077, and
Split Fiction. Each game opens its public detail page. Discover remains its own
page at `/discover`.

The guest page is visible while the session check runs and during a sign-in
status outage. The sidebar still offers a retry when the check fails. After a
verified Steam sign-in, the existing library summary and recommendation preview
load at `/`. Requested destinations such as `/recommendations` still resume
after login. Guest Home uses static game selections and public Steam artwork
without account reads.

Verified on localhost at 320, 390, 820, and 1440 px with keyboard focus, loaded
Steam artwork, and navigation between Home, Discover, and game details. The
browser regression checks cover session loading, retry, expiry, sign-out, and
login return with simulated Steam sessions.

## Lookscout layout adaptation

GameRec uses the split hero, grouped actions, and repeatable card and list
layouts shown in the published previews of the Lookscout low-fidelity kit.
The previews supplied the layout reference because the live Figma frames were
unavailable in this session. [Lookscout kit and previews](https://www.freefigmatemplates.com/gallery/lofi-wireframe-kit)

| GameRec surface | Layout adaptation |
| --- | --- |
| Guest Home | Browse and Steam sign-in sit alongside a linked Witcher 3 feature. A three-game gallery follows. |
| Discover | Wide screens place the introduction alongside the search and filters. Smaller screens stack them. Prompts and results use the full content width. |
| Signed-in Home and Recommendations | The library summary is grouped in a panel. Shared game cards keep cover, title, search evidence, and actions together. |
| Library and Saved Games | Both use the same framed list with artwork, metadata, and actions aligned by row. |
| Game details | The description and game information sit side by side on wide screens. Long category lists use the full panel width. |

Shared gutters align the frame, header search, and page content. Section and
card spacing use common tokens. GameRec retains its Inter typography, dark
palette, and Steam artwork. Routing, authentication, APIs, and recommendation
ranking use the existing implementations.

Chromium checks used the local catalogue for public screens and simulated Steam
sessions for private screens. The layout review covered guest Home, Discover,
search results, game details, signed-in Home, Recommendations, Library, and Saved
Games at 320, 390, 820, 1024, and 1440 px. A separate keyboard pass verified prompt
selection, search submission, and focus return after closing an explanation.
ESLint, TypeScript, and the Vite production build passed. The browser suite
passed 261 cases on the final layout. The remaining sign-out assertion was
scoped to the account control and passed in a 32-case auth and saved-games rerun.
