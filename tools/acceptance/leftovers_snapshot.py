"""Recover a retained viewer run in a disposable snapshot; never calls a model."""
import json
import os
import re
from pathlib import Path

# Keep the acceptance isolated from machine credentials and real agents.
os.environ['BTI_ENV_FILE'] = str(Path('acceptance/no.env').resolve())
os.environ['BTI_AGY_BIN'] = ''
os.environ['BTI_CLAUDE_BIN'] = ''

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from bti.draft.review import _revision, save_report
from bti.editor import export_api, state_api
from bti.editor.common import ApiError
from bti.output import hooks
from bti.visual import leftovers

root = Path('acceptance/projects')
d = root / 'arnolfini-v3'
run_id = 'ba67c88ab506488e840aad1d1d57748e'
run = d / 'cache' / 'visual_review' / run_id
report = leftovers.recover_run(run)
# The older edit template wrote notes.md rather than cannot_fix.json. Preserve
# the original notes and associate their explicit per-moment descriptions.
report['repairs'], report['edit_notes'] = [], []
for round_no in (1, 2):
    note_file = run / f'edit_notes_round{round_no}.md'
    if not note_file.is_file():
        report['edit_notes'].append({'round': round_no, 'note': 'Original edit notes were unavailable.'})
        continue
    notes = note_file.read_text(encoding='utf-8')
    changes = {}
    for line in notes.splitlines():
        if line.startswith('- **m'):
            head = line.split('**', 2)[1]
            for mid in re.findall(r'm\d{3}', head):
                changes[mid] = line
    # The final beads shot is m093; the earlier notes discuss m094's
    # immediately adjacent thread view, so make that connection explicit.
    if 'm094' in changes:
        changes['m093'] = 'Adjacent thread view m094: ' + changes['m094']
    report['repairs'].append({'round': round_no, 'moments': list(changes),
                              'instruction': 'Retained original edit notes', 'changes': changes})
    report['edit_notes'].append({'round': round_no, 'note': f'Full original notes: review_leftovers_edit_notes_round{round_no}.md'})
current = {s.get('id') for s in json.loads((d / 'storyboard.json').read_text(encoding='utf-8')).get('shots', [])}
report['standing'] = [item for item in report['standing'] if item['shot'] in current]
report['warnings'] = [item for item in report['warnings'] if item['shot'] in current]
report['revision'] = _revision(d)
save_report(d, report)
out = Path('acceptance/output')
hooks.register(root, out)
result = hooks.notify(root, d.name, 'visual review done', force=True)
assert result and result.get('folder'), result
folder = Path(result['folder'])
doc = json.loads((folder / 'review_leftovers.json').read_text(encoding='utf-8'))
print('folder:', folder.resolve())
print('items:', [(i.get('shot'), i.get('moment'), i.get('time'), i.get('code'), i.get('still')) for i in doc['items']])
expected = {'s_m043', 's_m048', 's_m055', 's_m060', 's_m093'}
assert expected <= {i['shot'] for i in doc['items']}
print('additional unresolved earlier findings:', sorted({i['shot'] for i in doc['items']} - expected))
assert all((folder / i['still']).is_file() for i in doc['items'])
state_api.visual_composition_needs = lambda d: []
state = state_api.build_state(root, d.name, output_root=out)
action = next(a for a in state['next_actions'] if a['id'] == 'export.start')
print('before:', action['ready'], action['needs'])
assert 'review_leftovers_accepted' in action['needs']
app = FastAPI()
app.state.projects_root = root
app.include_router(export_api.router)
@app.exception_handler(ApiError)
async def error(_, e):
    return JSONResponse({'detail': e.detail, **e.extra}, status_code=e.status)
export_api.run.start = lambda d: {'id': 'fake-export'}
with TestClient(app) as client:
    endpoint = '/api/projects/arnolfini-v3/export'
    assert client.post(endpoint + '/start').json()['code'] == 'review_leftovers_need_owner'
    assert client.post(endpoint + '/accept-leftovers', json={'actor': 'agent:test', 'base_rev': report['revision']}).status_code == 403
    assert client.post(endpoint + '/accept-leftovers', json={'base_rev': report['revision']}).status_code == 200
    assert client.post(endpoint + '/start').status_code == 200
state = state_api.build_state(root, d.name, output_root=out)
action = next(a for a in state['next_actions'] if a['id'] == 'export.start')
print('after:', action['ready'], action['needs'])
assert 'review_leftovers_accepted' not in action['needs']
print('acceptance passed (export was faked)')
