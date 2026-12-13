"""Detect Vietnamese orthography in screen text."""
import re
import unicodedata

_COMMON_VI = re.compile(
    r"(?<!\w)(?:của|và|người|những|các|một|bức\s+tranh|chân\s+dung|chú\s+thích|hình|vợ|chồng|ông|bà|này|đây|được|là|nguoi|nhung|duoc|chan\s+dung|chu\s+thich|buc\s+tranh)(?!\w)",
    re.IGNORECASE,
)

_VI = re.compile(r"[ăđơưảạằắẳẵặầấẩẫậẻẽẹềếểễệỉĩịỏọồốổỗộờớởỡợủũụừứửữựỷỹỵ]", re.I)

def has_vietnamese(value):
    if isinstance(value, str):
        text = unicodedata.normalize("NFC", value)
        return bool(_VI.search(text) or _COMMON_VI.search(text))
    if isinstance(value, dict):
        return any(has_vietnamese(v) for v in value.values())
    if isinstance(value, list):
        return any(has_vietnamese(v) for v in value)
    return False

# Text-bearing parameters, by technique; fields such as region ids are not text.
_TEXT_FIELDS = {
    'MAP-01': ('region_label',),
    'X-ANN-01': ('text', 'sub'), 'X-ANN-02': ('title', 'artist_year'),
    'LAY-01': ('caption_left', 'caption_left_sub', 'caption_right', 'caption_right_sub'),
    'DOC-01': ('reading', 'original'), 'NUM-01': ('caption', 'source'),
    'X-CARD-01': ('title', 'subtitle'), 'X-CARD-02': ('title', 'artist', 'year', 'subtitle'),
    'ID-MARK-01': ('title', 'subtitle'),
}
_LIST_FIELDS = {'MAP-01': {'places': ('name',)}, 'KEY-01': {'labels': ('text',)},
                'NUM-01': {'rows': ('value', 'label', 'units')}}


def text_fields(technique, params):
    """Yield mutable containers and keys for visible text, including hand edits."""
    if not isinstance(params, dict):
        return
    names = {'text', 'title', 'subtitle', 'sub', 'name', 'label', 'artist', 'artist_year', 'year',
             'caption', 'reading', 'original', 'quote', 'credit_text', 'label_text',
             'anchor_caption', 'region_label', 'role'}
    def walk(value, parent=''):
        if isinstance(value, dict):
            for key, child in value.items():
                visible = (key in names or key.startswith(('caption_', 'label_')) or
                           key.endswith(('_text', '_label', '_caption', '_caption_sub', '_captions')) or
                           (key == 'by' and 'title' in value) or
                           (parent == 'captions' and isinstance(child, str)) or
                           (parent == 'places' and key == 'name') or
                           (parent in ('labels', 'rows') and key in ('name', 'text', 'label', 'value', 'units')) or
                           (technique == 'NUM-01' and key == 'source'))
                if visible and isinstance(child, str):
                    yield value, key
                elif isinstance(child, (dict, list)):
                    yield from walk(child, key)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                if isinstance(child, str) and (parent in ('labels', 'texts', 'lines', 'captions') or parent.endswith('_captions')):
                    yield value, index
                else:
                    yield from walk(child, parent)
    yield from walk(params)


def violations(storyboard):
    for shot in storyboard.get('shots', []):
        for item in [shot, *(shot.get('overlays') or [])]:
            if not isinstance(item, dict):
                continue
            for obj, key in text_fields(item.get('technique', ''), item.get('params')):
                if has_vietnamese(obj[key]):
                    yield {'shot': shot.get('id'), 'technique': item.get('technique'), 'field': key, 'text': obj[key]}
