# Personio fixtures (SYNTHETIC)

Written for this project; nothing here was recorded from a real tenant. The feed shape follows
Personio's public XML feed (`<workzag-jobs>`, `<position>`, `<jobDescriptions>`,
`<jobDescriptionCombined>`), and the employer, "Northwind Robotics", is fictional.

- `feed_en.xml`: 3 positions, at most 2 `jobDescription` sections each, every CDATA body cut to 500
  characters (descriptions end mid-sentence on purpose).
- `feed_default_language.xml`: 1 position with **empty `<jobDescriptions>`**, as the vendor's
  default-language feed can be, which is why the connector always requests a language.

No recruiter or contact fields appear. Hosts are the vendor's `*.jobs.personio.de` pattern with the
invented tenant `northwind`; no request is ever made.
