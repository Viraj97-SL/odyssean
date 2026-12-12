# Hacker News "Who is hiring?" fixtures (SYNTHETIC)

Written for this project; nothing here was recorded. The shapes follow the HN Search API by
Algolia (`search_by_date` hits and `items/<id>` trees). The thread title is the generic recurring
one and the thread and story ids are kept because tests refer to them; the comment ids, companies,
posts and URLs are invented ("Lumenfield", "Tern Aerial", "Brickwright"; `.example` hosts).

| File | Content |
|---|---|
| `search_whoishiring.json` | 3 hits (December and November "Who is hiring?" plus a "Who wants to be hired?" thread the connector must skip). |
| `thread_items.json` | 3 top-level comments (two in London, one in Rotterdam), each with one synthetic reply. |

Synthetic personal data is **included on purpose** so the strip has something to remove: poster
handles `example_poster_1` to `example_poster_3`, `jobs@example.com`, a handle mention and a
Slack-style `@` handle in the first comment, and "Contact Jane Doe, our recruiter. Phone +44 20
7946 0000." (an Ofcom drama-range number) in the second. `Jane Doe` is not a real recruiter. The
pound sign and typographic apostrophes appear as served by the API.
