# Article discovery and social alerts

The normal Aegis harvest now has 96 publisher search domains in 26 groups. These are topic-specific search hints. The separate 62-entry source registry still controls permissions. Neither number represents successful live coverage. The planner preserves the query, host, read and byte limits of the selected profile.

## What runs by default

The shared harvest may substitute one generic web query with a public search for YouTube videos, X posts and Instagram posts or reels. Reddit requires approved access. Explicit source reads, publisher-only requests, server restrictions and channel restrictions take priority. Plans without a spare generic slot can still recognize suitable links returned by existing searches. Search results depend on the provider's index.

The report exposes matching items in Discussion through `social_signals`. Missing dates remain unknown. Aegis labels undated search hits as discussion and excludes them from the recent alert count. A dated lead in the requested Trending window, or the default 48 hours, can be a recent lead. Posts are discovery material. They do not raise an article count, determine a verdict, measure virality or prove an allegation.

## Optional official APIs

Set `AEGIS_SOCIAL_APIS=true` on the server and configure just the platforms available to the operator. Leave credentials out of Git and the frontend. No token exchange or refresh runs in this application. The operator manages provider access, quotas and token expiry. Setting `AEGIS_SOCIAL_DISCOVERY=false` disables these new routes. The older local-only integration is separate.

| Platform | Server settings | Scope |
| --- | --- | --- |
| Reddit | `REDDIT_APPROVED_ACCESS=true`, `REDDIT_ACCESS_TOKEN`, `REDDIT_USER_AGENT` | [OAuth search](https://www.reddit.com/dev/api/#GET_search), latest submissions. Use the approved application's identifying user agent. |
| X | `X_BEARER_TOKEN` | [Recent posts](https://docs.x.com/x-api/posts/search-recent-posts) with expanded links. Internally the channel is called twitter. |
| YouTube | `YOUTUBE_API_KEY` | [Video search](https://developers.google.com/youtube/v3/docs/search/list), title and description previews. No transcript or comments. |
| Instagram | `INSTAGRAM_USER_ID`, `INSTAGRAM_ACCESS_TOKEN` | [Tagged media](https://developers.facebook.com/docs/graph-api/reference/shadow-ig-user/tags) for the authorized professional account, filtered locally by topic. No global Instagram keyword API is assumed. |

The official search routes share a seven-second ceiling and the existing discovery budget. Each makes at most one request, with redirects and retries disabled. The profile may admit fewer routes. Each topic-matched preview can supply one observed outbound HTTPS article link. Multiple posts linking to a single article share a read, with parent IDs retained. Aegis fetches the article independently and checks its body, date and relevance. The post timestamp cannot stand in for the article date.

Inspect `retrieval_trace.social_discovery` for per-platform configuration and outcomes. Under harvesting, compare `social_previews`, `recent_social_leads`, `social_article_candidates` and `social_article_bodies`. A captured article still has to pass downstream qualification. These are per-scan results, with no new push notifications.

## Optional publisher polling

Set `RSS_INGESTION_ENABLED=true` and `AEGIS_PUBLISHER_RSS=true` on a single background worker to add one Indian and one international feed per cycle. The eight feed addresses come from [Hashiverse](https://github.com/hashiverse/news-feeds/blob/main/feeds.opml) and [Plenary](https://github.com/plenaryapp/awesome-rss-feeds). Their current availability has not been verified. No polling was enabled during development.

The worker takes at most two dated first-party entries per direct feed within 48 hours. It keeps the original total intake bound of three times `RSS_MAX_ITEMS` per cycle. The existing ingestion agent deduplicates claims. A headline is a claim to check, even if it came directly from a publisher.

## Extraction replay

The typed WebAdapter previously flattened HTML and retained its first 4,000 characters. It now uses the existing semantic extractor and records truncation at 20,000 characters. HTML that lacks a recognized article container can use the [Scrapling](https://github.com/D4Vinci/Scrapling) selector fallback. It parses already fetched markup. The transport remains Aegis' guarded public reader. The tested parser version was 0.4.15.

For an offline comparison, use [Mozilla Readability's test pages](https://github.com/mozilla/readability/tree/ab4027a8b37669745016869a37a504727992b2ba/test/test-pages) and run the following from the Aegis root.

```powershell
python -m scripts.benchmarks.replay_publisher_text C:\path\to\readability\test\test-pages
python -m pytest tests/unit/test_social_discovery.py tests/unit/test_multi_publisher.py tests/unit/test_rss_ingestion.py -q
```

Each score is the percentage of unique five-word sequences from the reference text present in the extracted text, ignoring case and punctuation. The mean gives each page equal weight.

| Saved page | Previous reader | Updated reader |
| --- | ---: | ---: |
| BBC | 47.51% | 98.15% |
| CNN | 98.30% | 98.30% |
| CNET | 57.25% | 99.38% |
| Engadget | 27.44% | 98.97% |
| New York Times | 20.10% | 99.00% |
| The Verge | 73.06% | 99.48% |
| Mean | 53.94% | 98.88% |

All six archived pages used existing semantic extraction rules. The improvement comes from applying that reader to the previously capped adapter. Separate synthetic tests exercise Scrapling's fallback. This small replay does not measure live discovery, overall fact-check accuracy or the incremental benefit of Scrapling on live publishers.
