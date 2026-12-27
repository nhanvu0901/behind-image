"""Viewer review of composed visual-script moments."""
from __future__ import annotations

import logging
import os

from bti.draft.review import ReviewError, ISSUE_CODES, _validate, _incomplete_warning
from bti.visual.helpers import CLOSING_VIEW_GUIDANCE
from bti.identity.end_screen import SHOT_ID as END_SCREEN_ID

VISUAL_ISSUE_CODES = {**ISSUE_CODES, 'main_painting_partial': 'review_main_painting_partial', 'named_not_seen': 'review_named_not_seen', 'camera_restless': 'review_camera_restless',
                      'mark_unneeded': 'review_mark_unneeded', 'mark_missing': 'review_mark_missing',
                      'map_timing_clipped': 'review_map_timing_clipped', 'key_label_far': 'review_key_label_far',
                      'clip_shorter_than_shot': 'review_clip_shorter_than_shot'}
VISUAL_CODES = frozenset(VISUAL_ISSUE_CODES)
TIER1_WARN_CODES = frozenset({'map_timing_clipped', 'key_label_far', 'clip_shorter_than_shot', 'camera_restless'})
MARK_OPPOSITES = {'mark_unneeded': 'mark_missing', 'mark_missing': 'mark_unneeded'}
# A review-driven edit fixes what was flagged with pictures already in the pool: it never starts a picture
# search, so it gets a shorter agent budget that fits inside one job window with room to spare.
REVIEW_EDIT_LIMITS = {'minutes': 20, 'steps': 100}
logger = logging.getLogger(__name__)

def canonical_code(code):
    return 'picture_mismatch' if code == 'named_not_seen' else code


LABELS = {'picture_mismatch': 'Hình không đúng nội dung lời dẫn',
          'main_painting_partial': 'Ảnh tranh chính chỉ chụp một phần tác phẩm',
          'named_not_seen': 'Không thấy rõ vật được gọi tên',
          'text_wrong': 'Chữ trên hình sai, lặp hoặc không thêm thông tin',
          'context_missing': 'Thiếu thông tin để theo dõi',
          'picture_repeated': 'Hình lặp lại không có lý do',
          'camera_restless': 'Máy quay chuyển động không hợp lý',
          'mark_unneeded': 'Dấu chỉ không cần thiết',
          'mark_missing': 'Thiếu dấu chỉ hoặc chữ đọc',
          'map_timing_clipped': 'Nhãn hoặc đường đi trên bản đồ bị cắt trước khi kết thúc cảnh',
          'key_label_far': 'Nhãn chú thích nằm quá xa chi tiết được gọi tên',
          'clip_shorter_than_shot': 'Clip hoặc hoạt họa ngắn hơn thời lượng cảnh'}


def _ignore_unknown(shot, code):
    logger.warning('Ignoring unknown visual review code %r for shot %s', code[:120], shot)


def _validate_answer(ids, answer, *, allow_missing=False):
    from .leftovers import partial_main_finding

    found = _validate(ids, answer, allow_missing=allow_missing, codes=VISUAL_CODES, on_unknown=_ignore_unknown)
    if any(len(problems) > 1 for problems in found.values()):
        raise ReviewError('at most one finding is allowed per shot')
    for problems in found.values():
        if not problems:
            continue
        raw = problems[0]
        code = 'main_painting_partial' if partial_main_finding(raw) else canonical_code(raw['code'])
        problem = {'code': code, 'detail': raw['detail']}
        if code in MARK_OPPOSITES or code == 'picture_mismatch':
            for field in (('moment', 'thing') if code in MARK_OPPOSITES else ('moment',)):
                value = raw.get(field)
                if isinstance(value, str) and 0 < len(value.strip()) <= 120:
                    problem[field] = value.strip()
        problems[0] = problem
    return found


def _row_moments(row):
    mids = row.get('moments') or ([row['moment']] if row.get('moment') else [])
    return [m for m in mids if isinstance(m, str) and m]


def _mark_target(row, problem):
    if problem['code'] not in MARK_OPPOSITES:
        return None
    moments = _row_moments(row)
    moment = problem.get('moment') or (moments[0] if len(moments) == 1 else None)
    if moment not in moments:
        return None
    # Older answers can match when their descriptions identify the same thing verbatim.
    thing = problem.get('thing') or problem['detail']
    return moment, ' '.join(thing.casefold().split())


# A finding of one label of a set of labels on one view is judged with the set (fix 2): the edit gets the whole set as its scope,
# and a set that loses a member while the others stay and the member's word is still spoken is reported (report-only, never an error).
LABEL_SET_BROKEN = 'label_set_broken'
_SET_STOPWORDS = frozenset({'the', 'a', 'an', 'of', 'and', 'in', 'on', 'at', 'to', 'its', 'his', 'her', 'their'})


def _norm(text):
    return ' '.join(str(text or '').casefold().split())


def _label_key(label):
    return _norm(label.get('region')), _norm(label.get('text'))


def _label_set(row):
    """The labels drawn on the row's one view (one shot, its moments joined), when there are two or more of them."""
    seen, out = set(), []
    moments = set(_row_moments(row))
    for label in row.get('labels') or []:
        if not isinstance(label, dict) or label.get('moment') not in moments or not label.get('text'):
            continue
        key = _label_key(label)
        if key not in seen:
            seen.add(key)
            out.append(label)
    return out if len(out) >= 2 else []


def _set_member(labels, problem):
    """The one label of `labels` a mark_unneeded finding names, or None."""
    if problem.get('code') != 'mark_unneeded' or not labels:
        return None
    for text in (problem.get('thing'), problem.get('detail')):
        said = _norm(text)
        if not said:
            continue
        hits = [lb for lb in labels if _norm(lb['text']) and (_norm(lb['text']) in said or said in _norm(lb['text'])
                                                               or (lb.get('region') and _norm(lb['region']) in said))]
        if len(hits) == 1:
            return hits[0]
    return None


def _set_scope_line(row, labels, member):
    texts = ', '.join(f'"{lb["text"]}"' for lb in labels)
    moments = ', '.join(dict.fromkeys(lb['moment'] for lb in labels))
    return (f"{row['id']}: nhãn \"{member['text']}\" thuộc một bộ nhãn trên cùng góc nhìn ({texts}; moment {moments}). "
            'Phạm vi sửa là cả bộ: xét cả bộ, không xét riêng một nhãn. Giữ đủ mọi nhãn của bộ, hoặc bỏ cả bộ khi cả bộ thật sự không cần. '
            'Nếu lý do là vị trí (nhãn nằm đè lên vật khác hoặc bị cắt), đó là lỗi vẽ: giữ cả bộ và ghi vào out/cannot_fix.json.')


def _words_name(words, text):
    """True when the spoken words still name the label's part (each meaningful word of the label is spoken)."""
    spoken = set(_norm(words).replace(',', ' ').replace('.', ' ').split())
    wanted = [w for w in _norm(text).replace(',', ' ').split() if w not in _SET_STOPWORDS and len(w) > 1]
    return bool(wanted) and all(w in spoken for w in wanted)


def _broken_sets(sets, rows):
    """For each label set held before an edit, the members missing after it while others of the set remain and the member's word is
    still spoken over those moments. `sets`: {view key: labels}; returns [(labels, removed, kept, shot id, words)]."""
    out = []
    for labels in sets.values():
        moments = {lb['moment'] for lb in labels}
        now_rows = [r for r in rows if moments.intersection(_row_moments(r))]
        after = {_label_key(lb) for r in now_rows for lb in r.get('labels') or [] if isinstance(lb, dict) and lb.get('moment') in moments}
        words = ' '.join(r.get('words', '') for r in now_rows)
        removed = [lb for lb in labels if _label_key(lb) not in after]
        kept = [lb for lb in labels if _label_key(lb) in after]
        removed = [lb for lb in removed if _words_name(words, lb['text'])]
        if removed and kept and now_rows:
            out.append((labels, removed, kept, now_rows[0]['id'], words))
    return out


def _with_neighbours(ids, changed):
    """Include the preceding and following shot for camera and cut context."""
    return {sid for i, sid in enumerate(ids) if changed.intersection(ids[max(0, i - 1):i + 2])}


def needs_mismatch_repair(report):
    from .leftovers import items_for_report, partial_main_finding

    return not report.get("mismatch_repair_done") and any(
        canonical_code(item.get("code")) == "picture_mismatch" and not partial_main_finding(item)
        for item in items_for_report(report)
    )


def review_and_repair(rows_now, review, edit, *, previous_report=None, evidence_run_id=None, checkpoint=None, repair_mismatches=False, tier1_findings=None):
    """Review, allow two ordinary repairs, then one automatic pass for picture mismatches."""
    from bti.longjob import PartError
    from .leftovers import partial_main_finding

    rows = rows_now()
    current = {r['id']: r for r in rows}
    ids = list(current)
    baseline = previous_report or {}
    resume = baseline if baseline.get('checkpoint') else {}
    fingerprints = baseline.get('shot_fingerprints', {})
    old_order = baseline.get('shot_order', [])
    removed = set(old_order) - current.keys()
    changed = {sid for sid in ids if sid not in fingerprints or current[sid].get('fingerprint') != fingerprints[sid]}
    if resume:
        pending = [sid for sid in ids if sid in changed]
    elif len(changed) + len(removed) > len(ids) / 2:
        pending = ids
    else:
        affected = _with_neighbours(ids, changed) | _with_neighbours(old_order, removed)
        pending = [sid for sid in ids if sid in affected]
    carried = set(ids) - set(pending)
    incremental = resume.get('incremental', bool(carried))
    verified = set(carried)
    outstanding = {sid: problem for sid, problem in resume.get('active_findings', {}).items() if sid in carried}
    resumed_findings = {finding['shot']: finding for finding in resume.get('standing', []) if finding['shot'] in outstanding}
    first_round = {(sid, finding['code']): finding['first_round'] for sid, finding in resumed_findings.items()}
    mismatch_repair_done = bool(baseline.get('mismatch_repair_done') and (resume or not changed and not removed))
    if repair_mismatches and not resume and needs_mismatch_repair(baseline):
        for finding in baseline.get('standing', []):
            sid = finding.get('shot')
            if sid in carried and canonical_code(finding.get('code')) == 'picture_mismatch' and not partial_main_finding(finding):
                outstanding[sid] = {**finding, 'code': 'picture_mismatch'}
                resumed_findings[sid] = finding
                first_round[(sid, 'picture_mismatch')] = finding.get('first_round', 1)
    first_moment = {}
    evidence = {sid: finding.get('evidence_run_id') for sid, finding in resumed_findings.items()}
    repaired_marks = {tuple(key): value for key, value in resume.get('repaired_marks', [])}
    warnings = []
    history = list(resume.get('history', []))
    current_moments = {mid for row in rows for mid in _row_moments(row)}
    cannot_fix = [note for note in resume.get('cannot_fix', []) if note.get('moment') in current_moments
                  and note.get('code') != LABEL_SET_BROKEN]
    # Label sets an edit broke (fix 2): watched to the end of the run; a set still broken is reported, and gets a cannot_fix note when no edit
    # wrote one for its moments. `set_repairs`: shot id -> the line that asks the next edit to make the set whole again.
    set_watch = list(resume.get('label_set_watch', []))
    set_repairs = dict(resume.get('label_set_repairs', {}))
    repairs = list(resume.get('repairs', []))
    edit_notes = list(resume.get('edit_notes', []))
    rounds = resume.get('rounds', 0)
    cleared_moments = set()
    reviewed_after_repair = set()
    # Shots an edit left unchanged, and moments it reported it cannot fix, are not sent to the next edit again.
    left_by_edit = set()
    refused_moments = set(resume.get('refused_moments', []))
    missing_by_shot = {}
    fallback_codes = {"picture_mismatch", "context_missing"}
    t1_list = list(tier1_findings) if tier1_findings is not None else list(resume.get('tier1_findings', []))

    def snapshot():
        pictures_not_found = []
        for sid, row in current.items():
            if row.get('pictures_not_found'):
                pictures_not_found.extend({**want, 'shot': sid} for want in row['pictures_not_found'])
            elif sid in missing_by_shot:
                pictures_not_found.append(missing_by_shot[sid])
        from .leftovers import _finding_key
        still_affected = {(mid, _finding_key(problem)) for sid, problem in outstanding.items()
                          for mid in _row_moments(current.get(sid, {}))}
        checked = reviewed_after_repair | cleared_moments
        remaining_notes = [note for note in cannot_fix if note.get('moment') not in checked
                           or (note.get('moment'), _finding_key(note)) in still_affected]
        report_warnings = list(warnings)
        rows_now_ = list(current.values())
        for watched in set_watch:
            for labels, removed, kept, sid, words in _broken_sets({0: watched['labels']}, rows_now_):
                names = ', '.join(f'"{lb["text"]}"' for lb in removed)
                others = ', '.join(f'"{lb["text"]}"' for lb in kept)
                moments = sorted({lb['moment'] for lb in labels})
                report_warnings.append({'level': 'info', 'code': LABEL_SET_BROKEN, 'shot': sid, 'words': words,
                                        'message': f'Bộ nhãn bị thiếu: đã bỏ nhãn {names} trong khi {others} vẫn còn '
                                                   f'và lời dẫn vẫn gọi tên phần đó (lượt sửa {watched["round"]}).'})
                # The edit's own note on the set stays while the set is broken, even when a later look found nothing else wrong there.
                own = [note for note in cannot_fix if note.get('moment') in moments]
                remaining_notes.extend(note for note in own if note not in remaining_notes)
                if not own and not any(note.get('moment') in moments for note in remaining_notes):
                    remaining_notes.append({'moment': moments[0], 'code': LABEL_SET_BROKEN, 'round': watched['round'],
                                            'finding': f'Bộ nhãn {", ".join(chr(34) + lb["text"] + chr(34) for lb in labels)} mất nhãn {names}.',
                                            'drawn': f'Còn {others}.',
                                            'rule': 'Các phần được gọi tên thành một bộ thì được gắn nhãn cả bộ, hoặc không nhãn nào.',
                                            'tried': 'Đã yêu cầu lượt sửa đặt lại nhãn hoặc bỏ cả bộ.'})
        standing = []
        for sid, problem in outstanding.items():
            row = current.get(sid, {})
            if 'moment' in problem and problem['moment'] not in _row_moments(row):
                problem = {key: value for key, value in problem.items() if key != 'moment'}
            if prior := problem.get('opposing_review'):
                detail = (f"{problem['detail']} Giữ kết quả sau lượt sửa {prior['round']}. "
                          f"Nhận xét trước khi sửa: {prior['detail']}")
                problem = {**problem, 'detail': detail}
            report_warnings.append({'level': 'warn', 'code': VISUAL_ISSUE_CODES[problem['code']], 'shot': sid,
                                    'words': row.get('words', ''), 'message': f"{LABELS[problem['code']]}: {problem['detail']}"})
            standing.append({**problem, 'shot': sid, 'first_round': first_round.get((sid, problem['code']), 1),
                             'row': row, **({'evidence_run_id': evidence[sid]} if evidence.get(sid) else {})})
        # Findings inherited from a finished review retain their original evidence.
        inherited = carried - outstanding.keys()
        for finding in baseline.get('standing', []):
            if finding.get('shot') in inherited:
                mid = current[finding['shot']].get('moment')
                attempts = [r for r in baseline.get('repairs', []) if mid in r.get('moments', [])]
                standing.append({**finding, 'evidence_run_id': finding.get('evidence_run_id') or baseline.get('run_id'),
                                 'repair_attempts': finding.get('repair_attempts', attempts)})
        report_warnings.extend(w for w in baseline.get('warnings', []) if w.get('shot') in inherited)
        carried_moments = {mid for sid in carried for mid in _row_moments(current[sid])}
        if not resume:
            remaining_notes.extend(note for note in baseline.get('cannot_fix', []) if note.get('moment') in carried_moments)
        reported_missing = {item.get('shot') for item in pictures_not_found}
        pictures_not_found.extend(item for item in baseline.get('pictures_not_found', [])
                                  if item.get('shot') in carried and item.get('shot') not in reported_missing)
        if evidence_run_id is not None:
            verified_fingerprints = {sid: row['fingerprint'] for sid, row in current.items()
                                     if sid in verified and 'fingerprint' in row}
        else:
            verified_fingerprints = {}
        for finding in t1_list:
            code = finding.get('code')
            if code in TIER1_WARN_CODES and code in VISUAL_ISSUE_CODES:
                sid = finding.get('shot', '')
                row = current.get(sid, {})
                report_warnings.append({'level': 'warn', 'code': VISUAL_ISSUE_CODES[code], 'shot': sid,
                                        'words': row.get('words', ''), 'message': f"{LABELS[code]}: {finding.get('detail', '')}"})
        return {'rounds': rounds, 'mismatch_repair_done': mismatch_repair_done, 'warnings': report_warnings, 'history': history, 'cannot_fix': remaining_notes,
                'standing': standing, 'repairs': repairs, 'edit_notes': edit_notes,
                'pictures_not_found': pictures_not_found, 'carried_over_shots': len(carried),
                'tier1_findings': t1_list,
                'shot_order': list(current), 'shot_fingerprints': verified_fingerprints}

    def save_progress(*, repair_next=True):
        checkpoint({**snapshot(), 'checkpoint': True, 'incremental': incremental,
                    'active_findings': outstanding if repair_next else {},
                    'repaired_marks': list(repaired_marks.items()), 'refused_moments': sorted(refused_moments),
                    'label_set_watch': set_watch, 'label_set_repairs': set_repairs})

    while pending or outstanding or (repair_mismatches and not mismatch_repair_done):
        if pending:
            answer = review(pending)
            findings = _validate_answer(pending, answer)
            if answer.get('incomplete'):
                warnings.append(_incomplete_warning(answer['incomplete']))
            history.append(findings)
            unread = set(answer.get('unreviewed') or [])
            for sid in pending:
                if sid in unread:
                    continue
                verified.add(sid)
                evidence[sid] = evidence_run_id
                outstanding.pop(sid, None)
                row = current[sid]
                if rounds:
                    reviewed_after_repair.update(_row_moments(row))
                if row.get('pictures_not_found') or sid in missing_by_shot:
                    findings[sid] = [p for p in findings[sid] if p['code'] not in fallback_codes]
                if not findings[sid]:
                    cleared_moments.update(_row_moments(row))
                if findings[sid]:
                    problem = findings[sid][0]
                    seen = [first_moment[(mid, problem['code'])] for mid in _row_moments(current.get(sid, {}))
                            if (mid, problem['code']) in first_moment]
                    first_round.setdefault((sid, problem['code']), min(seen, default=len(history)))
                    for mid in _row_moments(current.get(sid, {})):
                        first_moment.setdefault((mid, problem['code']), first_round[(sid, problem['code'])])
                    target = _mark_target(row, problem)
                    if target:
                        prior = repaired_marks.get((*target, MARK_OPPOSITES[problem['code']]))
                        if prior:
                            problem = {**problem, 'opposing_review': prior}
                    outstanding[sid] = problem
            if checkpoint:
                save_progress()
        ordinary = rounds < 2 and not mismatch_repair_done and not (baseline and not resume and not changed and not removed)
        affected = [(current[sid], p) for sid, p in outstanding.items()
                    if ordinary and p['code'] != 'main_painting_partial' and 'opposing_review' not in p
                    and sid in current and _row_moments(current[sid])
                    and sid not in left_by_edit and not refused_moments.intersection(_row_moments(current[sid]))]
        listed = {row['id'] for row, _ in affected}
        set_rows = [current[sid] for sid in set_repairs
                    if ordinary and sid in current and sid not in listed and _row_moments(current[sid])
                    and not refused_moments.intersection(_row_moments(current[sid]))]
        targeted = not affected and not set_rows and repair_mismatches and not mismatch_repair_done
        if targeted:
            affected = [(current[sid], p) for sid, p in outstanding.items()
                        if sid in current and p['code'] == 'picture_mismatch' and _row_moments(current[sid])]
            affected = [({**row, 'moments': [p['moment']]} if p.get('moment') in _row_moments(row) else row, p)
                        for row, p in affected]
            covered = {mid for row, _ in affected for mid in _row_moments(row)}
            for item in snapshot()['cannot_fix']:
                mid = item.get('moment')
                if mid not in covered and canonical_code(item.get('code')) == 'picture_mismatch' and not partial_main_finding(item):
                    row = next((row for row in current.values() if mid in _row_moments(row)), None)
                    if row:
                        problem = {'code': 'picture_mismatch', 'detail': item.get('finding') or LABELS['picture_mismatch']}
                        affected.append(({**row, 'moments': [mid]}, problem))
                        covered.add(mid)
            mismatch_repair_done = True
        if not affected and not set_rows:
            break
        # A mark_unneeded finding on one label of a set of labels on one view: the whole set is the edit's scope.
        sets_before, scope_lines = {}, []
        for row, p in affected:
            labels = _label_set(row) if not targeted else []
            if labels:
                sets_before[row['id']] = labels
                member = _set_member(labels, p)
                if member:
                    scope_lines.append(_set_scope_line(row, labels, member))
        for row in set_rows:
            if labels := _label_set(row):
                sets_before[row['id']] = labels
            scope_lines.append(set_repairs[row['id']])
        set_repairs = {}
        ids = list(dict.fromkeys([*(mid for row, _ in affected for mid in _row_moments(row)),
                                  *(mid for row in set_rows for mid in _row_moments(row)),
                                  *(lb['moment'] for labels in sets_before.values() for lb in labels)]))
        instruction = ('Sửa các vấn đề khi xem video sau đây, chỉ dựa vào lời dẫn và nguồn của dự án. '
                       'Có thể chọn vùng khác, ảnh khác đã có trong kho hoặc bỏ một ý định hiển thị. '
                       'Không yêu cầu ảnh mới và không thêm chữ không cần thiết.\n' +
                       '\n'.join(f"{row['id']} ({', '.join(_row_moments(row))}): {LABELS[p['code']]}: {p['detail']}" for row, p in affected))
        if targeted:
            instruction += ('\nĐây là lượt sửa cuối, chỉ sửa hình không khớp lời dẫn trong các moment trên. '
                            'Nếu hình mượn mâu thuẫn với câu, có thể thay `show` bằng góc nhìn trên tranh đã ghi trong `else`. '
                            'Sau khi thay, hình vẫn phải phù hợp với câu. Giữ nguyên mọi moment ngoài phạm vi.')
        if scope_lines:
            instruction += '\n' + '\n'.join(scope_lines)
        if any(p['code'] == 'camera_restless' for _, p in affected):
            instruction += '\nVới máy quay chuyển động không hợp lý, giữ góc trước (cùng show, hold) hoặc đổi move.'
        if any(p['code'] == 'mark_missing' for _, p in affected):
            instruction += ('\nTheo PLAN.md, thêm `read` khi lời dẫn đọc hoặc dịch chữ trong tranh. '
                            'Thêm nhãn (`labels`) hoặc dấu chỉ (`point`) cho chi tiết nhỏ hay một vật trong số nhiều vật giống nhau '
                            'khi lời dẫn gọi tên. Đặt chữ đọc, nhãn hoặc dấu chỉ trên góc nhìn có chi tiết đó. '
                            'Không đánh dấu tay, mặt, thân người, quần áo hoặc vật đã thấy rõ.')
        # The edit workspace adds CLOSING_VIEW_GUIDANCE to the task itself.
        # Reserve the attempt before the edit can commit any project changes.
        rounds += 1
        if checkpoint:
            save_progress()
        prior_fingerprints = {sid: row.get('fingerprint') for sid, row in current.items()}
        try:
            result = edit(ids, instruction)
        except PartError as exc:
            if not targeted or exc.code not in ('validation_failed', 'picks_auto_no_output'):
                raise
            result = {'cannot_fix_note': 'Lượt sửa cuối chưa tạo được kịch bản hình hợp lệ. ' + str(exc)}
        for row, problem in affected:
            target = _mark_target(row, problem)
            if target:
                repaired_marks.setdefault((*target, problem['code']),
                                          {'code': problem['code'], 'detail': problem['detail'], 'round': rounds})
        repairs.append({'round': rounds, 'moments': ids, 'instruction': instruction, 'changes': result.get('changes', {})})
        if result.get('cannot_fix_note'):
            edit_notes.append({'round': rounds, 'note': result['cannot_fix_note']})
        edit_notes.extend({'round': rounds, 'moment': item['moment'], 'note': item['note']}
                          for item in result.get('kept_pictures', []))
        edit_notes.extend({'round': rounds, 'moment': issue['moment'], 'note': issue['message']}
                          for issue in result.get('issues', []) if issue.get('outside_scope'))
        edit_notes.extend({**issue, 'round': rounds, 'note': issue['message']}
                          for issue in result.get('issues', []) if issue.get('code') == 'clip_taken_out')
        cannot_fix.extend({**item, 'round': rounds} for item in result.get('cannot_fix', []) if isinstance(item, dict))
        refused_moments.update(item['moment'] for item in result.get('cannot_fix', [])
                               if isinstance(item, dict) and isinstance(item.get('moment'), str))
        sent = {row['id']: prior_fingerprints[row['id']] for row, _ in affected}
        missing = {} if targeted else result.get('missing') or {}
        previous = current
        current = {r['id']: r for r in rows_now()}
        removed = previous.keys() - current.keys()
        changed = set(result.get('changed', [])) | {
            sid for sid, row in current.items()
            if sid not in prior_fingerprints or row.get('fingerprint') != prior_fingerprints[sid]
        }
        left_by_edit.update(sid for sid, fingerprint in sent.items()
                            if sid in current and sid not in changed and current[sid].get('fingerprint') == fingerprint)
        if targeted:
            for row, problem in affected:
                if row['id'] in current:
                    continue
                for sid, new in current.items():
                    if set(_row_moments(row)).intersection(_row_moments(new)):
                        outstanding.setdefault(sid, problem)
                        evidence.setdefault(sid, evidence.get(row['id']))
        affected = changed
        if incremental and not targeted:
            affected = _with_neighbours(list(current), changed) | _with_neighbours(list(previous), removed)
        verified.intersection_update(current)
        verified.difference_update(changed)
        carried.intersection_update(verified)
        missing_by_shot = {sid: item for sid, item in missing_by_shot.items() if sid in current and sid not in changed}
        for labels, removed, kept, sid, words in _broken_sets(sets_before, list(current.values())):
            if not any(w['labels'] == labels for w in set_watch):
                set_watch.append({'labels': labels, 'round': rounds})
            if rounds < 2:
                names = ', '.join(f'"{lb["text"]}"' for lb in removed)
                set_repairs[sid] = (f"{sid}: lượt sửa trước đã bỏ nhãn {names} của bộ nhãn "
                                    f"({', '.join(chr(34) + lb['text'] + chr(34) for lb in labels)}) trong khi các nhãn khác vẫn còn "
                                    f"và lời dẫn vẫn gọi tên {names}. Đặt lại nhãn đó, hoặc bỏ cả bộ khi cả bộ thật sự không cần; "
                                    'nếu không đặt được vì vị trí, ghi vào out/cannot_fix.json.')
        pending = []
        for sid, row in current.items():
            row_mids = _row_moments(row)
            subject = next((missing[mid] for mid in row_mids if mid in missing), None)
            if subject and not row.get('pictures_not_found'):
                missing_by_shot[sid] = {'shot': sid, 'moment': row.get('moment'), 'search': subject}
            if sid in affected:
                pending.append(sid)
        for sid, problem in list(outstanding.items()):
            row = current.get(sid)
            if row is None:
                del outstanding[sid]
            elif problem['code'] in fallback_codes and (row.get('pictures_not_found') or sid in missing_by_shot):
                del outstanding[sid]
                cleared_moments.update(_row_moments(row))
        for sid, row in previous.items():
            if sid not in current:
                cleared_moments.update(_row_moments(row))
        # The loop makes one final look at the changed shots after the second repair.
        # A recorded fallback can still have unrelated text or camera faults.
        if checkpoint:
            save_progress(repair_next=bool(pending))
        # A live incremental run also checks nearby cuts. Its checkpoint only
        # invalidates shots changed by the edit.
        verified.difference_update(affected)
        carried.intersection_update(verified)
        if not pending and (not repair_mismatches or mismatch_repair_done):
            break
    return snapshot()


def _storyboard_notes(pdir):
    import json
    from pathlib import Path
    try:
        storyboard = json.loads((Path(pdir) / 'storyboard.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    notes = storyboard.get('compose_notes') if isinstance(storyboard, dict) else None
    return notes if isinstance(notes, list) else []


def omitted_marks_note(notes, ids):
    """Tell the edit which marks the composer left out, so it does not add the same mark back."""
    wanted = set(ids)
    omitted = [n for n in notes if isinstance(n, dict) and n.get('moment') in wanted
               and isinstance(n.get('what'), str) and 'omitted' in n['what']]
    if not omitted:
        return ''
    lines = '\n'.join(f"{n['moment']}: {n['what']}" for n in omitted)
    return ('\nChương trình dựng cảnh đã bỏ các dấu sau. Thêm lại đúng dấu đó trên cùng góc nhìn sẽ bị bỏ lần nữa: '
            'hãy đổi góc nhìn khi thật sự cần, hoặc ghi vào out/cannot_fix.json.\n' + lines)


def sample_time(shot, t0, t1):
    """Choose a time inside the first visible mark when its end is known."""
    from bti.scorecard.sheets import MARK_TECHNIQUES, POINTING_TECHNIQUES, shot_sample_time
    marks = [o for o in shot.get('overlays', []) if isinstance(o, dict) and o.get('technique') in MARK_TECHNIQUES
             and isinstance(o.get('_t0'), (int, float)) and isinstance(o.get('_t1'), (int, float))
             and min(t1, o['_t1']) > max(t0, o['_t0'])]
    points = [o for o in marks if o['technique'] in POINTING_TECHNIQUES]
    if points or marks:
        mark = min(points or marks, key=lambda o: o['_t0'])
        start, end = max(t0, mark['_t0']), min(t1, mark['_t1'])
        return (start + end) / 2
    return shot_sample_time(shot, t0, t1)


def _shot_moments(shots, visual, timing):
    """Map each shot id to the ordered list of visual moments it covers."""
    words = (timing or {}).get('words') or []
    beats = {b.get('id') for b in ((timing or {}).get('beats') or []) if isinstance(b, dict) and isinstance(b.get('id'), str)}
    valid_moments = [m for m in (visual or {}).get('moments', [])
                     if isinstance(m, dict) and isinstance(m.get('id'), str)
                     and (not beats or m.get('line') in beats)]
    by_id = {m['id']: m for m in valid_moments}
    shot_map = {s.get('id'): [] for s in shots if isinstance(s, dict) and s.get('id')}
    owner = {}
    for s in shots:
        sid = s.get('id')
        mid = s.get('moment')
        if sid and isinstance(mid, str) and mid in by_id and mid not in owner:
            owner[mid] = sid
    spans = [(s.get('id'), float(s['_t0']), float(s['_t1'])) for s in shots
             if isinstance(s, dict) and s.get('id') and isinstance(s.get('_t0'), (int, float)) and isinstance(s.get('_t1'), (int, float))]
    for m in valid_moments:
        mid = m['id']
        if mid in owner:
            shot_map[owner[mid]].append(m)
            continue
        w0, w1 = m.get('w0'), m.get('w1')
        if isinstance(w0, int) and isinstance(w1, int) and 0 <= w0 < w1 <= len(words):
            t_mid = (float(words[w0]['s']) + float(words[w1 - 1]['e'])) / 2.0
            target = next((sid for sid, t0, t1 in spans if t0 <= t_mid < t1), None)
            if target is None:
                t_s = float(words[w0]['s'])
                target = next((sid for sid, t0, t1 in spans if t0 <= t_s < t1), None)
            if target is not None:
                shot_map[target].append(m)
    return shot_map, by_id


def _naming_word_for_moment(moment, words, cast, regions):
    """Return `(word_index, thing_name)` when `moment` names a concrete thing, else None."""
    import re
    def _reg_thing(reg_name):
        for c in cast.values():
            if any(isinstance(sb, dict) and sb.get('region') == reg_name for sb in (c.get('shown_by') or [])):
                return c.get('name') or reg_name
        about_c = cast.get(moment.get('about'))
        if about_c and about_c.get('name'):
            return about_c['name']
        return (regions.get(reg_name) or {}).get('label') or reg_name

    for intent in moment.get('say') or []:
        if not isinstance(intent, dict):
            continue
        points = intent.get('point') or []
        if points:
            valid_pts = [pt for pt in points if isinstance(pt, dict) and isinstance(pt.get('word'), int) and 0 <= pt['word'] < len(words)]
            if valid_pts:
                things = list(dict.fromkeys(_reg_thing(pt.get('region', '')) for pt in valid_pts if pt.get('region')))
                return valid_pts[0]['word'], ', '.join(things) if things else ''
    for intent in moment.get('say') or []:
        if isinstance(intent, dict) and 'intro' in intent:
            who = intent.get('intro')
            wi = intent.get('word')
            if who in cast and isinstance(wi, int) and 0 <= wi < len(words):
                return wi, cast[who].get('name') or who
    about = cast.get(moment.get('about'))
    w0, w1 = moment.get('w0'), moment.get('w1')
    if about and about.get('kind') in ('person', 'place', 'work', 'thing') and isinstance(w0, int) and isinstance(w1, int) and 0 <= w0 < w1 <= len(words):
        def _toks(text):
            return re.findall(r'[^\W_]+', str(text or '').casefold(), re.UNICODE)
        span_toks = [_toks(words[k].get('w', '')) for k in range(w0, w1)]
        flat = [(k, t) for k, ts in enumerate(span_toks, start=w0) for t in ts]
        for alias in [about.get('name', ''), *(about.get('also') or [])]:
            ptoks = _toks(alias)
            if not ptoks:
                continue
            for idx in range(len(flat) - len(ptoks) + 1):
                if [t for _, t in flat[idx:idx + len(ptoks)]] == ptoks:
                    return flat[idx][0], about.get('name') or about.get('id', '')
    return None


# Movement frames are small (three in a row); a frame that names a thing keeps its full 640x360 for the checks.
SMALL_W, SMALL_H, BIG_W, BIG_H, SHEET_W, SHEET_MAX_SHOTS, SHEET_MAX_H = 426, 272, 640, 392, 1280, 6, 2600


def camera_line(keys, previous=None, size=None, *, planned_hold=False):
    """One plain line saying how a shot's camera moves, from its keys in painting pixels."""
    from bti.engine.camera_motion import turn_backs, mean_pose, same_view
    keys = [k for k in keys if isinstance(k, dict) and all(isinstance(k.get(a), (int, float)) for a in ('cx', 'cy', 'zoom'))]
    parts = []
    if len(keys) >= 2:
        z0, z1 = keys[0]['zoom'], keys[-1]['zoom']
        # Positions in frame units: a share of the frame's width or height.
        # The centre's travel in painting pixels, at the shot's mean zoom, so a pure zoom is not read as a move.
        zm = sum(k['zoom'] for k in keys) / len(keys)
        track = {'x': [k['cx'] * zm / 1920 for k in keys], 'y': [k['cy'] * zm / 1080 for k in keys]}
        turned = turn_backs(keys)
        axis = max(('x', 'y'), key=lambda a: (turned['cx' if a == 'x' else 'cy']['count'] > 0,
                                              max(track[a]) - min(track[a])))
        legs, last, direction = [], track[axis][0], 0
        for v in track[axis][1:]:
            if abs(v - last) < 0.03:
                continue
            d = 1 if v > last else -1
            if d == direction:
                legs[-1] += v - last
            else:
                legs.append(v - last); direction = d
            last = v
        names = ('left', 'right') if axis == 'x' else ('up', 'down')
        said = [f"{names[1] if leg > 0 else names[0]} {abs(leg) * 100:.0f}%" for leg in legs]
        back = any(v['count'] for v in turned.values())
        if said:
            parts.append(('moves ' if back or len(said) > 1 else 'drifts ' if abs(legs[0]) < 0.1 else 'moves ') + ' then '.join(said)
                         + (' (turns back)' if len(said) > 1 else ''))
        elif back:
            parts.append('turns back')
        zoom = (z1 / max(z0, 1e-9) - 1) * 100
        if abs(zoom) >= 3:
            parts.append(f"{'pushes in' if zoom > 0 else 'pulls out'} {abs(zoom):.0f}%")
    if not parts:
        parts.append('holds')
    # Same view as the shot before: the mean poses (what each shot shows overall) overlap by about 70% or more
    # and the zoom differs by less than about 25%. Not the poses at the cut: shots are chained, so a shot
    # always starts where the last one ended, and last-against-first would read every pull out or push in as a repeat.
    ok = lambda k: isinstance(k, dict) and all(isinstance(k.get(a), (int, float)) for a in ('cx', 'cy', 'zoom'))
    previous = [k for k in previous or [] if ok(k)]
    keys_ok = [k for k in keys if ok(k)]
    if planned_hold:
        parts.append('continues the view of the shot before')
    elif keys_ok and previous and size and size[0] and size[1]:
        similar, overlap = same_view(mean_pose(previous), mean_pose(keys_ok), size[0], size[1])
        if similar:
            parts.append(f'same view as the shot before (shares {overlap * 100:.0f}%)')
    return '; '.join(parts)


def _shot_marks(shot, covered, words):
    """List marks drawn on `shot` (`ring`, `dim`, `label`, `cutout`) with region, label text, and spoken word."""
    point_words = []
    label_words = []
    for m in covered:
        for intent in m.get('say') or []:
            if not isinstance(intent, dict):
                continue
            for pt in intent.get('point') or []:
                if isinstance(pt, dict) and isinstance(pt.get('region'), str) and isinstance(pt.get('word'), int) and 0 <= pt['word'] < len(words):
                    point_words.append([pt['region'], pt['word'], False])
            for lb in intent.get('labels') or []:
                if isinstance(lb, dict) and isinstance(lb.get('region'), str) and isinstance(lb.get('word'), int) and 0 <= lb['word'] < len(words):
                    label_words.append([lb['region'], lb.get('text'), lb['word'], False])

    def _word_at(t):
        if not isinstance(t, (int, float)) or not words:
            return None
        for w in words:
            s, e = w.get('s'), w.get('e')
            if isinstance(s, (int, float)) and isinstance(e, (int, float)) and s <= t < e:
                return w.get('w')
        best = min((w for w in words if isinstance(w.get('s'), (int, float))),
                   key=lambda w: abs(float(w['s']) - t), default=None)
        return best.get('w') if best else None

    def _take_point_word(region, t):
        candidates = [entry for entry in point_words if not entry[2] and entry[0] == region]
        if candidates:
            chosen = (min(candidates, key=lambda e: abs(float(words[e[1]]['s']) - t))
                      if isinstance(t, (int, float)) and isinstance(words[candidates[0][1]].get('s'), (int, float))
                      else candidates[0])
            chosen[2] = True
            return words[chosen[1]].get('w')
        return _word_at(t)

    def _take_label_word(region, text, t):
        candidates = [entry for entry in label_words if not entry[3] and entry[0] == region and entry[1] == text]
        if not candidates:
            candidates = [entry for entry in label_words if not entry[3] and entry[0] == region]
        if candidates:
            chosen = candidates[0]
            chosen[3] = True
            return words[chosen[2]].get('w')
        return _word_at(t)

    out = []
    for ov in shot.get('overlays') or []:
        if not isinstance(ov, dict):
            continue
        tid = ov.get('technique')
        params = ov.get('params') or {}
        if tid == 'AN-01':
            at = params.get('at')
            region = at if isinstance(at, str) else None
            out.append({'kind': 'ring', 'region': region, 'word': _take_point_word(region, ov.get('_t0'))})
        elif tid in ('HI-01', 'X-HI-01'):
            at = params.get('at')
            region = at if isinstance(at, str) else None
            out.append({'kind': 'dim', 'region': region, 'word': _take_point_word(region, ov.get('_t0'))})
        elif tid == 'AN-TEASE-01':
            at = params.get('at')
            region = at if isinstance(at, str) else None
            out.append({'kind': 'cutout', 'region': region, 'word': _word_at(ov.get('_t0'))})
        elif tid == 'KEY-01':
            ov_t0 = ov.get('_t0')
            for lb in params.get('labels') or []:
                if not isinstance(lb, dict):
                    continue
                region = lb.get('ref') if isinstance(lb.get('ref'), str) else None
                text = lb.get('text')
                t = (float(ov_t0) + float(lb.get('at') or 0.0)) if isinstance(ov_t0, (int, float)) else None
                out.append({'kind': 'label', 'region': region, 'text': text, 'word': _take_label_word(region, text, t)})
    return out


SHEET_THREADS = 6      # frames drawn at once for the contact sheets


def _render_frames(project, times, cancelled):
    """project.frame_at(t, 640) for every time, drawn on up to SHEET_THREADS threads, in the order given."""
    from concurrent.futures import ThreadPoolExecutor
    from bti.longjob import Cancelled

    def one(t):
        if cancelled():
            raise Cancelled()
        return project.frame_at(t, 640)

    workers = min(SHEET_THREADS, max(1, (os.cpu_count() or 2) // 2), len(times))
    if workers <= 1:
        return [one(t) for t in times]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(one, times))


def prepare_sheets(project, visual, storyboard, destination, *, ids=None, cancelled=lambda: False):
    """Render three movement frames and an additional frame for each named moment."""
    from pathlib import Path
    from PIL import Image, ImageDraw
    from bti.longjob import Cancelled
    dest = Path(destination); dest.mkdir(parents=True, exist_ok=True)
    wanted = set(ids) if ids is not None else None
    timing = project.timing() or {}
    words = timing.get('words') or []
    assets = (storyboard or {}).get('assets') or {}
    cast = {c['id']: c for c in (visual or {}).get('cast', []) if isinstance(c, dict) and c.get('id')}
    notes = (storyboard or {}).get('compose_notes') or []
    regions = {}
    for asset in assets.values():
        if isinstance(asset, dict) and isinstance(asset.get('regions'), dict):
            regions.update(asset['regions'])
    resolved_shots = [s for s in project.resolve().get('shots') or [] if s.get('id') != END_SCREEN_ID]
    shot_map, moments = _shot_moments(resolved_shots, visual, timing)
    from bti.scorecard.audit import frame_spans, measure_frame
    from bti.visual.tier1 import run_tier1_checks, _rel_seconds
    import json
    try:
        picks = json.loads((project.dir / 'picks.json').read_text(encoding='utf-8'))
    except (AttributeError, OSError, ValueError):
        picks = {}
    tier1_findings = run_tier1_checks({**(storyboard or {}), 'shots': resolved_shots}, picks=picks, visual=visual)
    tier1_by_shot = {}
    for item in tier1_findings:
        tier1_by_shot.setdefault(item.get('shot'), []).append(item)
    main = picks.get('main_asset')
    rows, sheets, paths, plans = [], [], [], []
    frame_no = 0
    previous_camera = None
    previous_show = None
    spans = frame_spans(storyboard or {}, timing)
    for shot in resolved_shots:
        if cancelled():
            raise Cancelled()
        sid = shot.get('id')
        keys = (shot.get('params') or {}).get('camera') or []
        asset_id = (((shot.get('slots') or {}).get('image') or {}).get('asset'))
        previous_keys = previous_camera[1] if previous_camera and previous_camera[0] == asset_id else None
        previous_camera = (asset_id, keys) if keys and asset_id else None
        moment = moments.get(shot.get('moment'), {})
        show = moment.get('show')
        planned_hold = bool(show) and show == previous_show and moment.get('move') == 'hold'
        previous_show = show
        if wanted is not None and sid not in wanted:
            continue
        t0, t1 = shot.get('_t0'), shot.get('_t1')
        if not isinstance(t0, (int, float)) or not isinstance(t1, (int, float)) or t1 <= t0:
            raise ReviewError('invalid resolved shot')
        covered = shot_map.get(sid, [])
        spoken = ' '.join(w['w'] for w in words if t0 <= float(w['s']) < t1)
        about = cast.get(moment.get('about'), {})
        eps = min(0.05, (t1 - t0) * 0.1)
        # Three movement frames (start, middle, end), never on a cut.
        candidates = [(shot.get('moment'), t0 + (t1-t0)*f, spoken, None) for f in (0.15, 0.5, 0.85)]
        footage = ((shot.get('slots') or {}).get('footage') or {}).get('asset')
        clip = assets.get(footage) or {}
        if shot.get('technique') == 'FOOT-01' and clip.get('kind') == 'video':
            params = shot.get('params') or {}
            played = t1 - t0
            duration = clip.get('duration')
            if isinstance(duration, (int, float)) and duration > 0 and params.get('end_behavior', 'hold') == 'hold':
                available = max(0, duration - params.get('source_in_s', 0)) / params.get('speed', 1)
                played = min(played, available)
            edge = min(0.001, played / 4)
            candidates = [(shot.get('moment'), t0 + offset, spoken, None)
                          for offset in (edge, played / 2, played - edge)]
        elif shot.get('technique') in ('MAP-01', 'TIME-01', 'TREE-01'):
            # The final frame should include all places, dates or names and any line drawn late in the shot.
            candidates[-1] = (shot.get('moment'), t1 - eps, spoken, None)
        naming = []
        for m in covered:
            hits = [(lb['word'], lb['text']) for intent in m.get('say', []) for lb in intent.get('labels', [])
                    if isinstance(lb.get('word'), int) and 0 <= lb['word'] < len(words)]
            if not hits:
                hit = _naming_word_for_moment(m, words, cast, regions)
                if hit is not None:
                    hits = [hit]
            mw0, mw1 = m.get('w0'), m.get('w1')
            m_words = ' '.join(w['w'] for w in words[mw0:mw1]) if isinstance(mw0, int) and isinstance(mw1, int) and 0 <= mw0 < mw1 <= len(words) else spoken
            for wi, thing in hits:
                t = max(t0 + eps, min(t1 - eps, float(words[wi]['s']) + 0.3))
                naming.append((m['id'], t, m_words, thing))
        candidates += naming
        if not naming and any(isinstance(o, dict) and isinstance(o.get('_t0'), (int, float)) and isinstance(o.get('_t1'), (int, float))
                              for o in shot.get('overlays', [])):
            # A shot with a timed mark keeps the frame where the mark shows, as before.
            t = sample_time(shot, t0, t1)
            if all(abs(t - c[1]) > 0.4 for c in candidates):
                candidates.append((shot.get('moment'), t, spoken, about.get('name')))
        plans.append((shot, sid, t0, t1, covered, spoken, moment, about, candidates, asset_id, keys, previous_keys, planned_hold))
    # The frames are drawn in parallel (the scene draws frames from several threads, as draw_check does), then laid out in order.
    frames = iter(_render_frames(project, [c[1] for plan in plans for c in plan[8]], cancelled))
    for shot, sid, t0, t1, covered, spoken, moment, about, candidates, asset_id, keys, previous_keys, planned_hold in plans:
        shot_frames, shot_tiles = [], []
        for index, (m_id, t, f_words, thing) in enumerate(candidates):
            frame_no += 1
            tw, th = (SMALL_W, SMALL_H) if index < 3 else (BIG_W, BIG_H)
            frame = next(frames)
            if frame is None or getattr(frame, 'ndim', 0) != 3:
                raise ReviewError('could not render shot ' + str(sid))
            image = Image.fromarray(frame[:, :, ::-1].astype('uint8')).convert('RGB').resize((tw, th - 32))
            tile = Image.new('RGB', (tw, th), 'black'); tile.paste(image, (0, 32))
            tag = f'#{frame_no} {sid}' + (f' ({m_id})' if m_id else '')
            ImageDraw.Draw(tile).text((8, 8), f'{tag}  {t:.2f}s', fill='white')
            shot_tiles.append(tile)
            frame_moment = moments.get(m_id, {})
            subject = cast.get(frame_moment.get('about'), {})
            names = [entry.get('region') for entry in subject.get('shown_by', []) if entry.get('region')]
            for intent in frame_moment.get('say', []):
                names.extend(mark['region'] for mark in (*intent.get('point', []), *intent.get('labels', [])) if mark.get('region'))
                if intent.get('read', {}).get('region'):
                    names.append(intent['read']['region'])
            facts = measure_frame(storyboard, timing, main, regions, names, t, spans=spans)
            facts['regions'] = []
            for name in dict.fromkeys(names):
                region = measure_frame(storyboard, timing, main, regions, [name], t, spans=spans, include_position=True)
                x, y = region['centre_x'], region['centre_y']
                position = None
                if x is not None and y is not None:
                    position = f'centre {x:.0%} across, {y:.0%} down'
                    if region['at_edge']:
                        position += '; at the edge'
                facts['regions'].append({'region': name, **region, 'position': position})
            shot_frames.append({'number': frame_no, 'moment': m_id, 'time': t, 'screen': facts,
                                'words': f_words, 'thing': thing})
        covered_ids = [m['id'] for m in covered] or ([shot['moment']] if shot.get('moment') else [])
        note_mids = set(covered_ids) | ({shot['moment']} if shot.get('moment') else set())
        asset = assets.get(asset_id) or {}
        camera = camera_line(keys, previous_keys, (asset.get('width'), asset.get('height')), planned_hold=planned_hold)
        # A shot's row holds its three movement frames and one named-moment frame; a sheet holds six rows and never splits a shot.
        height = SMALL_H + ((len(shot_tiles) - 3 + 1) // 2) * BIG_H
        if not sheets or sheets[-1]['shots'] >= SHEET_MAX_SHOTS or sheets[-1]['h'] + height > SHEET_MAX_H:
            sheets.append({'h': 0, 'shots': 0, 'placed': []})
        sheet = sheets[-1]
        for i, tile in enumerate(shot_tiles):
            if i < 3:
                x, y = i * SMALL_W, sheet['h']
            else:
                x, y = ((i - 3) % 2) * BIG_W, sheet['h'] + SMALL_H + ((i - 3) // 2) * BIG_H
            sheet['placed'].append((tile, x, y))
            shot_frames[i]['sheet'] = f'sheet-{len(sheets):03d}.jpg'
            # Where the picture lies on its sheet (x, y, width, height), so a still can be cut out later.
            shot_frames[i]['box'] = [x, y + 32, tile.width, tile.height - 32]
        sheet['h'] += height
        sheet['shots'] += 1
        raw_tr = shot.get('transition_in')
        tr_info = ({'technique': raw_tr.get('technique'), 'dur': raw_tr.get('dur')}
                   if isinstance(raw_tr, dict) and raw_tr.get('technique') else None)
        row = {'camera': camera, 'id': sid, 'number': shot_frames[0]['number'], 'moment': shot.get('moment'),
               'moments': covered_ids, 'start': t0, 'end': t1, 'transition_in': tr_info,
               'words': spoken, 'about': about.get('name'), 'why': moment.get('why'),
               'marks': _shot_marks(shot, covered, words),
               'pictures_not_found': _missing_fallbacks(visual, covered), 'compose_notes': [n for n in notes if n.get('moment') in note_mids],
               'frames': shot_frames}
        if shot.get('technique') == 'MAP-01':
            mp = shot.get('params') or {}
            row['map'] = {
                'places': [{'id': p.get('id'), 'name': p.get('name'), 'at': _rel_seconds(p.get('at'), t0)}
                           for p in mp.get('places') or [] if isinstance(p, dict)],
                'routes': [{'from': r.get('from'), 'to': r.get('to'), 'at': _rel_seconds(r.get('at'), t0),
                            'draw_s': r.get('draw_s'), **({'via': r['via']} if r.get('via') else {})}
                           for r in mp.get('route') or [] if isinstance(r, dict)],
                'push_s': mp.get('push_s'),
                'fade_s': mp.get('fade_s'),
                'dur': round(t1 - t0, 3),
            }
        if tier1_by_shot.get(sid):
            row['tier1_checks'] = tier1_by_shot[sid]
        rows.append(row)
    for number, held in enumerate(sheets, start=1):
        sheet = Image.new('RGB', (SHEET_W, held['h']), 'black')
        for tile, x, y in held['placed']:
            sheet.paste(tile, (x, y))
        path = dest / f'sheet-{number:03d}.jpg'; sheet.save(path, quality=85)
        paths.append(path)
    return rows, paths


def write_review_workspace(root, rows):
    import json
    from pathlib import Path
    from bti.visual.workspace import REPO
    root = Path(root); root.mkdir(parents=True, exist_ok=True); (root / 'out').mkdir(exist_ok=True)
    template = REPO / 'skills/visual_plan/REVIEW.template.md'
    task = template.read_text(encoding='utf-8') if template.exists() else (
        'Review every numbered shot using shots.json and the sheets. Write out/review.json with a shots list, '
        'one id and problems list per shot, at most one finding per shot. '
        f'Codes: {", ".join(VISUAL_ISSUE_CODES)}. Details in Vietnamese.')
    task += ('\nIf a shot lists pictures_not_found, its recorded fallback is expected. Check other visible faults as usual. '
             'Use main_painting_partial when the main image file itself shows only part of the original painting. An intentional close-up on a full reproduction is expected.\n')
    task += ('For mark_unneeded and mark_missing, also give the "moment" id from that shot and the "thing" it names. '
             'For "thing", copy the short phrase from the spoken words that identifies the specific thing or writing, '
             'even if the mark or view changes. For picture_mismatch also give the moment id where the picture contradicts the narration.\n')
    (root / 'TASK.md').write_text(task, encoding='utf-8')
    (root / 'shots.json').write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
    return root


def run_model_review(workspace, rows, *, project_dir=None, model=None, provider=None, ctx=None):
    """Request missing answers once; an incomplete answer is never called clean."""
    import json
    import shutil
    from pathlib import Path
    from bti.draft import run as draft_run
    from bti.draft.guard import Guard
    from bti.draft.inputs import DraftError
    from bti.longjob import Cancelled
    root = Path(workspace)
    if project_dir is not None and model is None:
        model = draft_run._resolve(Path(project_dir), 'review', None).model
    provider = provider or draft_run._agent_module(model)
    kwargs = {'model': model, 'timeout': 900, 'max_repairs': 0}
    if project_dir is not None:
        kwargs['guard'] = Guard(Path(project_dir))
    if ctx is not None:
        kwargs.update(cancel=ctx.cancelled, runner=ctx.run_process, **draft_run.review_lock_options(ctx))
        if kwargs.get("wait_for_lock"):
            kwargs["on_progress"] = lambda p: draft_run.show_agent_lock_wait(ctx, p)
    found = {}; requested = list(rows)
    for attempt in range(2):
        work = root if attempt == 0 else root / 'follow-up'
        write_review_workspace(work, requested)
        if attempt:
            for name in {f['sheet'] for row in requested for f in row.get('frames', [])}:
                shutil.copyfile(root / name, work / name)
        output = work / 'out/review.json'
        if output.exists():
            raise ReviewError('review output already exists')
        result = provider.run(work, **kwargs)
        if result.status == 'cancelled':
            raise Cancelled()
        if result.status != 'ok':
            code = getattr(result, 'error_code', None)
            if not code:
                code = ('draft_tampered' if result.status == 'tampered' else
                        draft_run.timeout_code(model) if result.status == 'timeout' else draft_run.error_code(model))
            raise DraftError(code, getattr(result, 'error_message', '') or 'viewer review failed',
                             retry_after_seconds=getattr(result, 'retry_after_seconds', None))
        try:
            if output.is_symlink() or output.parent.is_symlink() or output.stat().st_size > 2_000_000:
                raise ReviewError('review output is not a bounded regular file')
            answer = json.loads(output.read_text(encoding='utf-8'), parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
            partial = _validate_answer([r['id'] for r in requested], answer, allow_missing=True)
        except (OSError, UnicodeError, ValueError) as exc:
            if attempt:
                raise ReviewError('review output is invalid') from exc
            continue
        found.update(partial)
        requested = [r for r in rows if r['id'] not in found]
        if not requested:
            break
    result = {'shots': [{'id': r['id'], 'problems': found.get(r['id'], [])} for r in rows],
              'incomplete': len(requested)}
    if requested:
        result['unreviewed'] = [r['id'] for r in requested]
    return result


def _missing_fallbacks(visual, moments):
    missing = {w['id']: w.get('search') or w['id'] for w in (visual or {}).get('wanted', []) if w.get('status') == 'none'}
    return [{'want': part['want'], 'moment': m['id'], 'search': missing[part['want']]}
            for m in moments for show in [m.get('show') or {}]
            for part in show.get('pair', [show]) if part.get('want') in missing and part.get('else')]


def _rows(project, visual=None):
    from bti.draft.inputs import canon_hash
    from bti.visual.regions import _strings
    timing = project.timing() or {}
    words = timing.get('words') or []
    resolved = project.resolve()
    shots = [s for s in resolved.get('shots') or [] if s.get('id') != END_SCREEN_ID]
    assets = resolved.get('assets') or {}
    shot_map, _ = _shot_moments(shots, visual, timing) if visual else ({}, {})
    by_moment = {m.get('id'): m for m in (visual or {}).get('moments', []) if isinstance(m, dict)}
    out = []
    for shot in shots:
        start, end = shot.get('_t0'), shot.get('_t1')
        if not isinstance(start, (int, float)) or not isinstance(end, (int, float)):
            raise ReviewError('invalid resolved shot')
        covered = [m['id'] for m in shot_map.get(shot['id'], [])] or ([shot['moment']] if shot.get('moment') else [])
        spoken = [w for w in words if start <= float(w['s']) < end]
        missing = _missing_fallbacks(visual, shot_map.get(shot['id'], []))
        referenced = set(_strings(shot))
        pictures = {}
        for key in sorted(assets.keys() & referenced):
            asset = assets[key]
            regions = asset.get('regions') or {}
            pictures[key] = {**asset, 'regions': {name: regions[name] for name in sorted(regions.keys() & referenced)}}
        fingerprint = canon_hash([resolved.get('style'), resolved.get('canvas'), shot, spoken, pictures, missing])
        # The labels the visual script asks for on this shot's view, so a finding on one of a set is judged with the set (fix 2).
        labels = [{'moment': mid, 'region': lb.get('region'), 'text': lb.get('text')}
                  for mid in covered for intent in (by_moment.get(mid) or {}).get('say') or [] if isinstance(intent, dict)
                  for lb in intent.get('labels') or [] if isinstance(lb, dict) and lb.get('text')]
        out.append({'id': shot['id'], 'moment': shot.get('moment'), 'moments': covered,
                    'words': ' '.join(w['w'] for w in spoken), 'labels': labels, 'start': start, 'end': end,
                    'pictures_not_found': missing, 'fingerprint': fingerprint})
    return out


def changed_shots(before, after):
    """Detect changes in resolved shot timing as well as shot content."""
    previous = {shot['id']: shot for shot in before}
    return [shot['id'] for shot in after if previous.get(shot['id']) != shot]


def _previous_review(pdir, revision):
    """Read the latest visual verdicts, including checkpoints, across revisions."""
    import json
    from bti.draft.review import _report_path
    folder = _report_path(pdir, revision).parent
    reports = []
    for path in folder.glob('*.json'):
        try:
            doc = json.loads(path.read_text(encoding='utf-8'))
            if (isinstance(doc, dict) and doc.get('review_kind') == 'visual'
                    and isinstance(doc.get('shot_fingerprints'), dict)
                    and isinstance(doc.get('shot_order'), list)):
                reports.append((doc.get('reviewed_at') or '', path.name, doc))
        except (OSError, ValueError):
            continue
    return max(reports, default=('', '', None))[2]


def capture_review_baseline(pdir, *, visual=None):
    """Upgrade a complete, still-current review before an edit changes its source revision."""
    from bti.draft import review as legacy
    from bti.editor.common import save_lock
    from bti.engine.api import open_project
    from bti.visual import store

    if not (pdir / 'storyboard.json').is_file():
        return
    with save_lock(pdir):
        revision = legacy._revision(pdir)
        report = legacy.load_report(pdir, revision)
        if (not report or report.get('review_kind') != 'visual' or 'shot_fingerprints' in report
                or any(w.get('code') == 'review_incomplete' for w in report['warnings'])):
            return
        rows = _rows(open_project(pdir), visual if visual is not None else store.load(pdir))
        seen = {sid for findings in report.get('history', []) for sid in findings}
        legacy.save_report(pdir, {**report, 'shot_order': [r['id'] for r in rows],
                                  'shot_fingerprints': {r['id']: r['fingerprint'] for r in rows if r['id'] in seen}})


def run_job(pid, project_dir, model, ctx, *, edit_model=None, review_round=None, edit_fn=None, repair_mismatches=False, **seams):
    """Review and edit within one existing project-exclusive agent job."""
    import json
    import uuid
    from datetime import datetime, timezone
    from pathlib import Path
    from bti.engine.api import open_project
    from bti.visual import edit, store
    from bti.draft import review as legacy
    from bti.editor.common import save_lock
    from bti.longjob import Cancelled
    from bti.picks import websettings
    from bti.picks.auto.search import Web
    web_cfg = seams.pop('web', None)
    web_budget = Web(**(web_cfg if isinstance(web_cfg, dict) else websettings.for_run()))
    pdir = Path(project_dir)
    root = pdir / 'cache' / 'visual_review' / uuid.uuid4().hex
    root.mkdir(parents=True, exist_ok=True)
    revision = legacy._revision(pdir)
    inputs = legacy._input_signature(pdir)
    capture_review_baseline(pdir)
    previous = _previous_review(pdir, revision)
    counter = 0
    repair_model = edit_model or model
    def current_rows():
        if ctx.cancelled():
            raise Cancelled()
        return _rows(open_project(pdir), store.load(pdir))
    def check_current():
        if ctx.cancelled():
            raise Cancelled()
        if legacy._revision(pdir) != revision or legacy._input_signature(pdir) != inputs:
            raise ReviewError('project changed during visual review')
    def save_progress(result):
        with save_lock(pdir):
            check_current()
            legacy.save_report(pdir, {**result, 'revision': revision, 'inputs': inputs, 'review_kind': 'visual',
                                      'run_id': root.name, 'reviewed_at': datetime.now(timezone.utc).isoformat()})
    def review_shots(ids):
        nonlocal counter
        ctx.new_window()
        check_current()
        directory = root / str(counter); counter += 1
        if review_round:
            result = review_round(ids, directory)
        else:
            project = open_project(pdir)
            visual = store.load(pdir)
            storyboard = json.loads((pdir / 'storyboard.json').read_text(encoding='utf-8'))
            rows, _ = prepare_sheets(project, visual, storyboard, directory, ids=ids, cancelled=ctx.cancelled)
            if [r['id'] for r in rows] != ids:
                raise ReviewError('storyboard shots changed during review')
            result = run_model_review(directory, rows, project_dir=pdir, model=model, ctx=ctx)
        check_current()
        return result
    def edit_moments(ids, instruction):
        nonlocal revision, inputs
        ctx.new_window()
        check_current()
        instruction += omitted_marks_note(_storyboard_notes(pdir), ids)
        old_shots = open_project(pdir).resolve().get('shots') or []
        before = {m['id']: m for m in store.load(pdir).get('moments', [])}
        fn = edit_fn or edit.run_edit
        result = fn(pid, pdir, instruction, {'moments': ids}, model=repair_model, ctx=ctx, repair_regions=True,
                    web_budget=web_budget, allow_wanted=False, limits=REVIEW_EDIT_LIMITS, **seams)
        new_shots = open_project(pdir).resolve().get('shots') or []
        changed = changed_shots(old_shots, new_shots)
        revision = legacy._revision(pdir)
        new_inputs = legacy._input_signature(pdir)
        inputs_changed = new_inputs != inputs
        inputs = new_inputs
        after = {m['id']: m for m in store.load(pdir).get('moments', [])}
        changes = {}
        for mid in ids:
            old, new = before.get(mid) or {}, after.get(mid) or {}
            fields = {k for k in old.keys() | new.keys() if old.get(k) != new.get(k)}
            if fields:
                changes[mid] = {k: {'before': old.get(k), 'after': new.get(k)} for k in sorted(fields)}
        if changes or inputs_changed:
            changed_moments = set(changes) if not inputs_changed else set(ids)
            changed.extend(r['id'] for r in current_rows() if changed_moments.intersection(r['moments']))
        return {'changed': changed, 'changes': changes, 'missing': result.get('missing_moments', {}),
                'kept_pictures': result.get('kept_pictures', []), 'issues': result.get('issues', []),
                'cannot_fix': result.get('cannot_fix', []), 'cannot_fix_note': result.get('cannot_fix_note')}
    def _current_tier1():
        from bti.visual.tier1 import run_tier1_checks
        try:
            resolved_sb = open_project(pdir).resolve()
        except Exception:
            resolved_sb = json.loads((pdir / 'storyboard.json').read_text(encoding='utf-8'))
        try:
            picks_doc = json.loads((pdir / 'picks.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            picks_doc = {}
        return run_tier1_checks(resolved_sb, picks=picks_doc, visual=store.load(pdir))
    result = review_and_repair(current_rows, review_shots, edit_moments, previous_report=previous,
                               evidence_run_id=root.name, checkpoint=save_progress, repair_mismatches=repair_mismatches,
                               tier1_findings=_current_tier1())
    snapshot = {key: result.pop(key) for key in ('shot_order', 'shot_fingerprints')}
    result['web'] = web_budget.public()
    save_progress({**result, **snapshot})
    from bti.output import hooks
    hooks.notify(pdir.parent, pid, 'visual review done', force=True)
    ctx.progress(1.0, 'Đã xem lại storyboard.')
    return result


def start(pid, project_dir, *, manager=None, run_ok=False, model=None, **seams):
    """Start one review job, holding the same agent slot as visual editing."""
    from pathlib import Path
    from bti.draft import run as draft_run
    from bti.picks.auto import inputs, session
    from bti.longjob import Part, PartError
    from bti.visual import store
    pdir = Path(project_dir)
    if not store.load(pdir) or not (pdir / 'storyboard.json').is_file():
        raise inputs.AutoError('validation_failed', 'Cần kịch bản hình và storyboard.', 409)
    review_resolved = draft_run._resolve(pdir, 'review', model)
    edit_resolved = draft_run._resolve(pdir, 'picks', model)
    session.check_installed(review_resolved.model)
    if manager is None:
        from bti.longjob import manager
    other = draft_run.other_agent_job(pid, 'draft', manager, run_ok=run_ok, action='review')
    if other:
        raise inputs.AutoError('agent_job_running', 'Another agent is working on this project.', 409, job_id=other.get('id'))
    def run(ctx):
        try:
            return run_job(pid, pdir, review_resolved.model, ctx, edit_model=edit_resolved.model, repair_mismatches=run_ok, **seams)
        except ReviewError as exc:
            raise PartError('review_failed', str(exc)) from exc
        except draft_run.DraftError as exc:
            wait = exc.extra.get('retry_after_seconds') if exc.code in draft_run.RATE_LIMIT_CODES else None
            if hasattr(ctx, 'meta'):
                ctx.meta.update(draft_run.rate_limit_fields(wait))
            words = (draft_run.rate_limit_sentence(exc.code, wait) if wait is not None
                     else draft_run.vi(exc.code, exc.message))
            raise PartError(exc.code, words) from exc
    return manager.start(kind='draft', pid=pid, project_dir=pdir,
                         parts=[Part('review', 'Xem lại storyboard', run)],
                         meta={'action': 'review', 'visual_action': 'review', 'model': review_resolved.model, 'agent': review_resolved.public()})


from fastapi import APIRouter, Body, Request
router = APIRouter(prefix='/api/projects/{pid}/visual')


@router.post('/review')
def post_review(pid: str, request: Request, body: dict = Body(default={})):
    from bti.editor.common import ApiError
    from bti.editor.picks_api import _pdir
    from bti.editor.auto_api import actor_of
    from bti.auto import RUN_ACTOR
    from bti.picks.auto.inputs import AutoError
    from bti.draft.inputs import DraftError
    from bti.longjob import Busy
    try:
        result = start(pid, _pdir(request, pid), model=body.get('model'),
                       manager=getattr(request.app.state, 'longjob_manager', None), run_ok=actor_of(body) == RUN_ACTOR)
    except AutoError as exc:
        raise ApiError(exc.status, exc.message, code=exc.code, **exc.extra) from exc
    except DraftError as exc:
        raise ApiError(409, exc.message, code=exc.code) from exc
    except Busy as exc:
        raise ApiError(409, 'An agent job is already running.', code='busy', job_id=exc.job_id) from exc
    return {'job_id': result['id'], 'model': (result.get('meta') or {}).get('model'), 'agent': (result.get('meta') or {}).get('agent')}
