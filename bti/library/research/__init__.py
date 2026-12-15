"""Web research of one painting into the library (brief 2).

A job of the LIBRARY, not of a video: it finds the picture, reads what the web holds about it through You.com, has our own model write
a research text while SEEING the picture, has a second model check it in a new session, and keeps everything under
`library/research/<key>/run-<date>-<n>/`. Nothing enters the library before the run is accepted (`store.accept`).

Modules: `settings` (config), `budget` (calls, dollars, caps), `client` (the You.com calls of this job only), `store` (runs on disk and the
index of accepted ones), `pages` (web pages kept with paragraph numbers), `sessions` (model work folders containing copies), `passes` (the six
passes), `job` (the long job that runs them), `library` (an accepted run as a library source).
The old `bti/media/research.py` (video research scout) is a different, untouched thing.
"""
