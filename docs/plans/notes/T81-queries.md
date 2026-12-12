# T81 queries: broader Adzuna and Reed AI/ML searches

CHANGELOG: Adzuna and Reed now search 11 AI/ML phrases (added LLM engineer, generative AI engineer, applied scientist, NLP engineer, computer vision engineer, AI research engineer; dropped data engineer and data analyst) and fetch up to 4 (Adzuna) / 3 (Reed) pages per phrase.

Deviations: `ROLE_FAMILY_QUERIES` (dict keyed by role family) replaced by the tuple `SEARCH_QUERIES`; the "every role family" test became an AI/ML phrase test.
Quota: worst case 44 Adzuna and 33 Reed requests per run, against policy daily quotas of 200 and 400 (a test enforces runs fit within half the quota). Rate limits (15/min, 10/min) are unchanged and enforced by the HTTP client.
Follow-up: Reed `locationName=London` second pass and "machine learning scientist", "deep learning", "RAG" phrases were not added.
