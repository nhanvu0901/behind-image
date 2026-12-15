"""Shared narration targets and their validation tolerance."""
MAX_SENTENCE_WORDS = 25
ANSWER_MAX_WORDS = 60
CLOSING_MAX_WORDS = 80
ENDING_MIN_WORDS = 90
ENDING_MAX_WORDS = 140
OUTRO_MIN_WORDS = 12
OUTRO_MAX_WORDS = 28
END_SCREEN_HOLD_S = 8.0
CLOSING_MAX_TURN_BACK_FACTS = 3

GROUND_TARGET = (10, 15)
GROUND_TOLERANCE = (0.08, 0.18)
SOFTENERS_PER_1000 = 9
LOOK_INVITES_MAX = 5
WORDS_PER_THING = 8
BUDGET_WINDOW = 0.20              # a chapter may run this share under or over its outline budget (owner 2026-12-03)
OFF_LINE_MAX = 1 / 3              # owner 2026-12-04: "use 1/3"
OFF_LINE_TOLERANCE = 0.10
