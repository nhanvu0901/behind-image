from pathlib import Path
import re


def test_instructions_cover_varied_art_and_fit_the_budget():
    root = Path(__file__).resolve().parents[2] / 'skills/visual_plan'
    plan = (root / 'PLAN.template.md').read_text(encoding='utf-8')
    choose = (root / 'CHOOSE.template.md').read_text(encoding='utf-8')
    # The combined budget includes the bridge hold, the extension of the closing view through the outro and the
    # validator's own limits (caption length, opening and closing region areas, strip) stated in the plan.
    # It also includes the opening's turn exception, label sets, compared numbers, the time axis and the family tree (2026-12-12).
    # It also includes two-line captions and clip wants (2026-12-12).
    # It also includes the close hold, the locator with its enlarged detail, the opening's cut-outs and a reading's translation (2026-12-13).
    # It also includes the broader clip rule and how a clip is named (brief 9, 2026-12-14).
    # It also includes the limit on a borrowed picture that comes back (brief 1, 2026-12-15).
    # It also includes views counted as seen, the still-view limit, must_show and the chooser's sentences (2026-12-15).
    # It also includes one label for a borrowed picture (caption always, no name card there, a portrait's own title and
    # painter, the cast's second line under a person or place, no doubt word on screen, a work's year, a photographer is not a maker) (2026-12-17).
    assert len((plan + ' ' + choose).split()) <= 4112
    assert all(word in plan.lower() for word in ('portrait', 'landscape', 'religious', 'still life'))
    assert 'arnolfini' not in plan.lower()
    assert not re.search(r'\b(?:MAP|LAY|DOC|KEY|NUM|HI|AN|X-ANN)-\d', plan + choose)
    assert not re.search(r'\b\d+\s*(?:px|pixels?)\b', plan + choose, re.I)
    assert all(phrase in plan.lower() for phrase in ('face or figure', 'even if a similar picture', 'unfamiliar', 'two or more named things in one view are labels', 'labels** for two or more named things', 'never two pointers', 'fallback'))


def test_choose_instruction_mentions_the_validation_command():
    root = Path(__file__).resolve().parents[2] / 'skills/visual_plan'
    assert '{{CHECK_CMD}}' in (root / 'CHOOSE.template.md').read_text(encoding='utf-8')


def test_project_specific_names_and_phrases_do_not_enter_general_instructions():
    root = Path(__file__).resolve().parents[2]
    files = list((root / 'prompts').glob('*.md')) + list((root / 'skills/visual_plan').glob('*.template.md'))
    forbidden = ('giovanni', 'costanza', 'arnolfini', 'van eyck', 'trenta', 'hernoul', 'woman in green', 'brush of one hair')
    for path in files:
        text = path.read_text(encoding='utf-8').lower()
        assert all(term not in text for term in forbidden), path


def test_plan_limits_are_rendered_from_style():
    from bti.visual.workspace import render_plan
    from bti.engine.registry import load_bundle
    from bti.scorecard.targets import load_targets
    path = Path(__file__).resolve().parents[2] / 'skills/visual_plan/PLAN.template.md'
    raw = path.read_text(encoding='utf-8')
    for old in ('never under 2.5 seconds', '(three seconds or more)', 'about four times', 'name in at most three words'):
        assert old not in raw
    built = render_plan(raw)
    cfg = load_bundle('gae').style['compose']
    for value in (cfg['shot_min_s'], cfg['borrowed_min_s'], cfg['label_max_words'], load_targets()['region_repeat_max']):
        assert str(value) in built
    for key in ('SHOT_MIN_S', 'BORROWED_MIN_S', 'LABEL_MAX_WORDS', 'REGION_REPEAT_MAX', 'OPENING_VIEW_MIN_S',
                'OPENING_REGION_MIN_PCT', 'CLOSING_REGION_MIN_PCT'):
        assert '{{' + key + '}}' not in built
    assert 'at least 25% of the painting' in built and 'at least 10% of the painting' in built


def test_plan_states_the_validator_limits_it_used_to_contradict():
    root = Path(__file__).resolve().parents[2] / 'skills/visual_plan'
    plan = (root / 'PLAN.template.md').read_text(encoding='utf-8')
    choose = (root / 'CHOOSE.template.md').read_text(encoding='utf-8')
    assert 'twelve plain words' not in plan and 'in English, at most {{CAPTION_MAX_CHARS}} characters' in plan   # the number comes from plan_numbers (REVIEW-main B7)
    assert 'term: true' not in plan and '`strip` is true only' in plan
    assert 'no new view, move, mark or text' not in plan and 'at most one `pull` or `push`' in plan
    assert 'A concise English description' not in choose
