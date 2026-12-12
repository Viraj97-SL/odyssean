# ONS vacancy series fixture (SYNTHETIC values)

`ap2y_lms.json` follows the shape of the ONS time-series `data` endpoint (series AP2Y, dataset LMS):
`years`, `quarters` and `months` lists, an empty `sourceDatasets`/`relatedDocuments`/`versions`, and a
`description` block. The structure, labels and rolling-average month labelling (for example
`2026 SEP` labelled `2026 AUG-OCT`) are kept, but **every value is invented** for this project and
must not be read as a statistic. No request to ONS is ever made by the tests.
