"""Shared narration targets and their validation tolerance. One number, one place: the checks import these and the prompt builder
(`bti.script.prompting`) offers each as a `{{NAME}}` placeholder, so a prompt that names the number can take it from here."""
MAX_SENTENCE_WORDS = 25
ANSWER_MAX_WORDS = 80
CLOSING_MAX_WORDS = 80
ENDING_MIN_WORDS = 90
ENDING_MAX_WORDS = 160
OUTRO_MIN_WORDS = 8
OUTRO_MAX_WORDS = 28
END_SCREEN_HOLD_S = 8.0
CLOSING_MAX_TURN_BACK_FACTS = 3

GROUND_TARGET = (10, 15)
GROUND_TOLERANCE = (0.08, 0.18)
SOFTENERS_PER_1000 = 9
LOOK_INVITES_MAX = 5
WORDS_PER_THING = 8
BUDGET_WINDOW = 0.30              # a chapter may run this share under or over its outline budget (owner 2026-12-19)
TOTAL_OVER_BUDGET_WINDOW = 0.35   # total narration may run up to this share over outline target before warning
VIEWER_REWRITE_SLACK_WORDS = 25   # extra words allowed when rewriting a chapter for first-time viewer clarifications
CONTEXT_EXPLAIN_SLACK_WORDS = 80  # extra words allowed when inserting one modern-audience context clarification beat
OFF_LINE_MAX = 1 / 3              # owner 2026-12-04: "use 1/3"
OFF_LINE_TOLERANCE = 0.10

# the cold open (bti/script/cold_open.py imports these)
COLD_OPEN_MIN_WORDS = 35
COLD_OPEN_MAX_WORDS = 90
FIRST_LINE_MAX_WORDS = 25         # the first sentence of the cold open
COLD_OPEN_EARLY_WINDOW_WORDS = 72
BRIDGE_MIN_WORDS = 3
BRIDGE_MAX_WORDS = 14
# where the turn chapter of a steps video starts, in percent of the narration's words
TURN_MIN_PCT = 45
TURN_MAX_PCT = 68
