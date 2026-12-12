# Sponsor register fixtures (SYNTHETIC)

Written for this project. The register layout follows the Home Office "Register of licensed
sponsors: workers" CSV and the GOV.UK publication page, but every organisation name is invented,
the media id in the asset URL is a placeholder, and nothing was recorded. Tests never touch the
network.

| File | Notes |
|---|---|
| `register_sample.csv` | 20 invented sponsor rows (limited companies and one place of worship). Leading and trailing spaces, a quoted comma, upper and lower case towns, a temporary-worker rating and non-default routes are kept as quirks. |
| `publication_page.html` | Minimal page with the attachment link and a "view online" link, in the layout the connector parses. |
| `publication_page_no_csv.html` | The page with no CSV link, for the layout-change test. |
| `register_changed_layout.csv` | A CSV whose header differs from the register's. |
