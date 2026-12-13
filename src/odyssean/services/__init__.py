"""The service layer (FR-32, C69): one function per user action.

The CLI calls these functions today and the local UI will call the same ones, so behaviour
cannot diverge. Nothing here prints, prompts or exits: callers turn results and domain errors
into output and exit codes. `cv` and `profile` actions exist now; match, privacy and metrics
actions arrive with C70. Everything is local: no function here opens a network connection.
"""
