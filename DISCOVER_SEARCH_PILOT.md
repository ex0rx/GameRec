# Discover tag-aware search pilot

15 December 2026

## What changed

Discover recognises five Steam tags in descriptive searches. They are Story Rich, Choices Matter, Farming Sim, Relaxing, and FPS. It merges verified catalogue candidates into the existing vector results before applying the review floor and explicit filters. Matching several requested tags and matching RPG, Adventure, Simulation, or co-op metadata improve placement. Prominent Steam tags carry more weight, with popularity, review quality, and semantic similarity used to order comparable results. Discover cards show the tags that matched the query.

The existing vector path handles queries outside the pilot, exact catalogue titles, quoted queries, exclusions, and alternatives. Title autocomplete still uses its separate endpoint. Personalised recommendations use the original pipeline. The pilot uses one Qdrant search per request and adds no database migration, re-embedding, runtime Steam calls, or hosting service.

## Data and iterations

The [versioned Steam snapshot](src/gamerec/services/discover_tags.json) contains 370 unique app IDs. It was assembled from the first 50 visible game results for each of the five tags using Steam’s default and review-score sorts, plus six independently checked Store pages for the reported examples and comparison titles. Only single app entries were included. The first seven Store tags determine prominence. The FPS sample requires corroborating shooter or first-person evidence alongside a prominent FPS tag. Farming Sim also has to appear among the prominent tags. [Steam tag definitions](https://partner.steamgames.com/doc/store/tags) · [Example Steam tag search](https://store.steampowered.com/search/?tags=1742&category1=998&supportedlang=english&ignore_preferences=1)

Marvel’s Spider-Man Remastered is already in the hosted catalogue with missing review and genre metadata. For verified Discover matches, the pilot supplies the public Store’s 58,806 English reviews as a conservative review-count floor, its rounded 96% positive rating, genres, categories, and release date. Existing catalogue values take priority. The supplement is specific to Discover and comes from a dated snapshot. [Spider-Man Steam Store page](https://store.steampowered.com/app/1817070/Marvels_SpiderMan_Remastered/)

The first run moved several narrative games into the first page but overpromoted games with incidental farming or shooting. The second run tightened those tags and increased the role of semantic similarity for mixed queries. The final run incorporated tag prominence across the sample, which brought Spider-Man onto the first page and moved weaker narrative matches down.

## Before and after

I ran both versions of the local FastAPI endpoint against the same read-only hosted Neon and Qdrant data, asking for 20 results per query. All four requested games moved from outside the first 20 into the first 13 for both `story rich games` and `narrative-driven games`.

| Game | Baseline rank | Pilot rank |
| --- | --- | ---: |
| The Witcher 3 | Outside top 20 | 1 |
| Red Dead Redemption 2 | Outside top 20 | 3 |
| Cyberpunk 2077 | Outside top 20 | 4 |
| Marvel’s Spider-Man Remastered | Outside top 20 | 13 |

- `story-rich RPG with choices` returned Baldur’s Gate 3, The Witcher 3, and Kingdom Come: Deliverance II first, with both tags shown on all three.
- `story-rich co-op` ranked Split Fiction first and It Takes Two fifth. The co-op signal is a game-level feature, so it can also match games with a separate co-op mode.
- `cozy farming` ranked Rusty’s Retirement, Dinkum, and Coral Island first. Fields of Mistria was fourth. Stardew Valley was absent from the hosted PostgreSQL catalogue.
- `first-person shooter` ranked Counter-Strike 2 and Left 4 Dead 2 first. Apex Legends and DOOM Eternal appeared in the first ten.
- `Cyberpunk 2077` remained first in title autocomplete and Discover. Its Discover results and the unsupported query `survival crafting with friends` were identical between versions. RPG, year, and minimum-review filters were also exercised.

Across seven warm tagged probes in the final pass, median elapsed time rose from 2.47 to 3.15 seconds using the hosted services. This is a small comparison over a fixed query set. Tag coverage is limited to the snapshot, and the public deployment still serves its existing release.

## Verification

- Backend pytest suite with 1,223 passing and 151 skipped under its default selection. The focused tests verify candidate recovery, filtering, the exact-title guard, and the API response.
- All 259 Chromium tests passed. I replayed the measured Discover responses at 320, 390, and 1440 px and checked that matching tags were visible without horizontal overflow.
- Ruff, ESLint, TypeScript, Vite production build, and Impeccable’s changed-file detector passed. The Python wheel includes the Steam tag snapshot.

## Competitive shooter follow-up

The local baseline for `competitive shooter` put a co-op roguelite at rank 3 and a single-player shooter at rank 5. Counter-Strike 2 and Apex Legends were outside the top 20. `competitive FPS` found both games but ranked two primarily co-op games in its top five.

The follow-up recognises competitive and PvP shooter intent and retrieves from a separate, bounded set of 15 games. I used three Steam search listing pages to find candidates and checked 18 individual Store pages. To qualify, a game needed a verified Shooter tag and either PvP or both Competitive and Multiplayer. Software training titles were excluded. The FPS variant also requires verified FPS and First-Person tags. A result only displays tags confirmed for that game. For example, Apex Legends shows Shooter and PvP. The shared FPS snapshot stays intact. [Steam tag documentation](https://partner.steamgames.com/doc/store/tags) · [Counter-Strike 2](https://store.steampowered.com/app/730/) · [Apex Legends](https://store.steampowered.com/app/1172470/)

The final localhost run returned five competitive multiplayer shooters in the top five for `competitive shooter`. Apex Legends ranked ninth.

| Rank | Game |
| ---: | --- |
| 1 | Counter-Strike 2 |
| 2 | PUBG: BATTLEGROUNDS |
| 3 | THE FINALS |
| 4 | Counter-Strike: Source |
| 5 | Marvel Rivals |
| 9 | Apex Legends |

Counter-Strike 2 ranked first for `competitive FPS` and `PvP shooters`, with Apex eighth and ninth respectively. The complete top 20 remained identical for `first-person shooter`, `story rich games`, `shooter`, and the exact title `Counter-Strike 2`. The existing exclusion-query behavior was also identical. This ranking update is active on localhost after restarting the API.

## Explicit review preferences

Phrases such as `highly rated`, `highly reviewed`, `well-reviewed`, and `with positive reviews` favour games with positive reception backed by substantial review counts. The ranker combines confidence-adjusted review quality with logarithmic review volume. Mixed reception dampens the benefit of a high count. Review volume is a proxy for broad interest. Discover uses the gameplay phrase for retrieval and keeps the original query in the response. When a rated search asks for co-op, verified co-op support ranks ahead of review-only matches whenever the candidate pool contains it. Exact titles, quoted phrases, exclusions, and explicit filters retain their existing behavior.

Compared with the earlier quality-heavy ranking on localhost, the top 20 for `highly rated story rich games` moved from a median of about 41,000 reviews to 94,400. The candidate pool retained Story Rich evidence throughout the top 20. For `highly rated co-op roguelikes`, the median rose from about 3,800 to 6,300 and R.E.P.O. moved from third to first. Roguelike relevance still depends on the existing semantic index. `well-reviewed competitive shooters` kept a median of about 41,700 reviews. Plain story-rich and competitive shooter queries and the exact title `Cyberpunk 2077` returned identical top-20 results in this comparison.

## Default review ranking

Ordinary descriptive searches now blend the combined reception-and-volume score with the existing review weights. Explicit review requests use the combined score fully. The contribution of semantic similarity and verified tags stays the same. A matching title in the candidate pool, exact titles protected from query rewriting, queries with operators, and the separate title autocomplete keep their existing behavior.

In the localhost comparison, `competitive shooter` retained Counter-Strike 2 at rank 1 and moved Counter-Strike: Source from rank 4 to rank 2. Apex Legends remained in the first 20. All five leading `story rich games` results carried verified Story Rich evidence. The median review count stayed steady for both ordinary probes while their mean confidence-adjusted review quality rose. The exact `Cyberpunk 2077` query and both checked explicit review queries kept their result order. This change is active on localhost.

## Descriptions that combine several features

Discover recognises Open World, RPG, Story Rich, and Character Progression separately. Phrases such as `a strong story`, `a good narrative`, `build variety`, and `skill trees` share the same vocabulary. A composed query merges verified games with the normal vector candidates. The ranker gives most weight to how many requested features the game supports, then uses description similarity and review evidence. Candidates with sparse tags stay eligible, and cards display only features backed by the sources or catalogue metadata.

The bounded snapshot covers 24 Steam Store pages. Open World evidence requires that tag to appear among the seven leading Store tags. Character Progression requires evidence such as skill trees, perks, or unlockable abilities in a Store description or publisher material. The first pass exposed weaker Open World tags, including on a game described by its producer in terms of distinct open areas. The second pass tightened that evidence and added publisher-confirmed progression for Horizon Forbidden West and Assassin’s Creed Valhalla. [Cyberpunk build planner](https://www.cyberpunk.net/en/news/48958/build-planner-craft-your-cyberpunk-2077-and-phantom-liberty-builds) · [The Witcher 3 skill tree](https://www.thewitcher.com/us/en/news/52041/see-whats-new-in-the-witcher-3-wild-hunt-remastered) · [Horizon skill trees](https://blog.playstation.com/?p=355446) · [Valhalla skill tree](https://www.ubisoft.com/en-us/game/assassins-creed/news/7yFgrRjUkrtrkMjuEKcsUu/which-path-is-right-for-you)

| Local query | Before | After |
| --- | --- | --- |
| `Open-world RPG with deep character progression and a strong story` | The Witcher 3 and Cyberpunk 2077 outside top 20 | The Witcher 3 at #1 and Cyberpunk 2077 at #3 |
| `open-world games with build variety and a good narrative` | Both outside top 20 | Both in the top three |
| `story-driven open world role-playing games with skill trees` | The Witcher 3 at #1 and Cyberpunk 2077 at #5. Cards showed Story Rich alone. | The Witcher 3 at #1 and Cyberpunk 2077 at #3, both with all four features |
| `a good story and character builds in a huge world` | Both outside top 20 | Both in the top three |

All five leading results in each final test had evidence for every requested feature. Six of the top 20 had evidence for every feature for the original prompt. The complete results stayed identical for `story rich games`, `competitive shooter`, and `Cyberpunk 2077`. I verified all four feature labels and keyboard focus at 320, 390, and 1440 px. The backend suite passed 1,249 tests and the focused Chromium suite passed 39. The update is running on localhost.
