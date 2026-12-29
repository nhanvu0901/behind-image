"""The strict JSON shape of a visual script."""
from jsonschema import Draft202012Validator

from bti.picks.doc import CAPTION_BY_MAX, CAPTION_MAX

STR = {"type": "string", "minLength": 1}
INDEX = {"type": "integer", "minimum": 0}

def obj(properties, required=None):
    return {"type": "object", "properties": properties, "required": required if required is not None else list(properties), "additionalProperties": False}

def array(item, minimum=0):
    return {"type": "array", "items": item, "minItems": minimum}

REGION = obj({"region": STR})
PICTURE = obj({"picture": STR})
WHOLE = obj({"whole": {"const": True}})
FALLBACK = {"oneOf": [REGION, WHOLE]}
YEAR = {"type": "integer", "minimum": -3000, "maximum": 2100}
DATE_ITEM = obj({"date": YEAR, "label": STR, "word": INDEX, "accent": {"type": "boolean"}}, ["date", "label", "word"])
PERSON = obj({"id": STR, "name": STR, "sub": {"type": "string"}, "word": INDEX, "strong": {"type": "boolean"}}, ["id", "name", "word"])
TIE = obj({"from": STR, "to": STR, "kind": {"enum": ["descent", "marriage", "link"]}, "label": {"type": "string"}, "word": INDEX},
          ["from", "to", "kind"])
MAX_ANIMATIONS_PER_VIDEO = 7
ANIMATION_STYLES = [
    "archival_print",
    "etching_cutout",
    "gallery_wall",
    "ink_to_oil",
    "sketchbook_folio",
    "illuminated_theatre",
    "living_manuscript",
    "clockwork_explainer",
    "shadow_play_noir",
    "woodcut_epic",
]
NARRATIVE_STYLES = (
    "illuminated_theatre",
    "living_manuscript",
    "clockwork_explainer",
    "shadow_play_noir",
    "woodcut_epic",
)
SIGNATURE_STYLES = ANIMATION_STYLES + ["cartographic_map"]
VIA = {"oneOf": [
    STR,
    array({"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}, 1),
]}
ANIMATION_CUE = obj({"word": INDEX, "label": STR})
ANIMATION = obj({
    "id": STR,
    "style": {"enum": ANIMATION_STYLES},
    "title": STR,
    "subtitle": {"type": "string"},
    "scene": {"type": "string"},
    "beats": array(STR),
    "cues": array(ANIMATION_CUE, 3) | {"maxItems": 3},
    "lines": array(STR),
    "highlight": {"type": "string"},
    "picture_keys": array(STR),
    "status": {"enum": ["open", "ready", "none"]},
    "picture": {"type": ["string", "null"]},
}, ["id", "style", "title", "status", "picture"])
SHOW = {"oneOf": [REGION, PICTURE, WHOLE, obj({"want": STR, "else": FALLBACK}),
                  obj({"animation": STR, "else": FALLBACK}),
                  obj({"pair": {"type": "array", "items": {"oneOf": [PICTURE, obj({"want": STR, "else": FALLBACK})]}, "minItems": 2, "maxItems": 2}}),
                  obj({"map": obj({"places": array(STR, 1), "picture": STR, "via": VIA}, ["places"]), "else": FALLBACK}),
                  # A time axis (TIME-01): 3 to 5 dated events the narration states, each grown on the word that says it.
                  obj({"dates": obj({"items": array(DATE_ITEM, 3) | {"maxItems": 5}}), "else": FALLBACK}),
                  # A relations tree (TREE-01): 3 or more people and the ties the narration states between them.
                  obj({"relations": obj({"people": array(PERSON, 3) | {"maxItems": 14}, "ties": array(TIE, 2)}), "else": FALLBACK})]}
POINT = obj({"region": STR, "word": INDEX})
READ = obj({"region": STR, "text": STR, "translation": STR}, ["region", "text"])
KEY_LABEL = obj({"region": STR, "text": STR, "word": INDEX}, ["region", "text"])
INTENT = {"oneOf": [obj({"intro": STR, "word": INDEX}), obj({"point": array(POINT, 1)}),
                    obj({"read": READ}), obj({"labels": array(KEY_LABEL, 1)}),
                    obj({"number": {"oneOf": [obj({"text": STR, "of": STR}),
                                              # 2 to 3 values the sentence compares, each shown on the word that states it
                                              obj({"rows": array(obj({"text": STR, "of": STR, "word": INDEX}), 2) | {"maxItems": 3}})]}})]}
CAST = obj({"id": STR, "kind": {"enum": ["person", "place", "work", "thing", "idea", "text"]},
            "name": STR, "also": array(STR), "strip": {"type": "boolean"},
            "sub": {"type": "string"}, "shown_by": array({"oneOf": [REGION, PICTURE]}), "term": {"type": "boolean"}},
           ["id", "kind", "name", "also", "strip", "sub", "shown_by"])
PART_VIEW_KINDS = frozenset(("work", "object", "document", "place"))
PART_REGION_PREFIX = "WANTPART_"
WIDER_ENTRY = {"oneOf": [
    STR,
    {"type": "object", "properties": {
        "search": STR,
        "step": {"type": "integer", "enum": [2, 3]},
        "kind": {"enum": ["portrait", "work", "place", "object", "document", "photo", "event", "other"]},
        "what": {"type": "string"},
    }, "required": ["search"], "additionalProperties": False},
]}
WANTED = obj({"id": STR, "subject": STR, "kind": {"enum": ["portrait", "work", "place", "object", "document", "clip"]},
              "search": STR, "alt": array(STR), "period": {"enum": ["then", "later", "today", None]},
              "status": {"enum": ["open", "found", "none"]}, "picture": {"type": ["string", "null"]}, "tried": array(STR),
              "refused": array(STR), "must_show": STR, "part_region": STR,
              "wider": {"type": "array", "items": WIDER_ENTRY, "maxItems": 2}},
             ["id", "subject", "kind", "search", "alt", "period", "status", "picture", "tried"])
MOMENT = obj({"id": STR, "line": STR, "w0": INDEX, "w1": INDEX, "about": {"type": ["string", "null"]},
              "show": SHOW, "move": {"enum": ["hold", "push", "travel", "pull"]}, "from": STR,
              "say": array(INTENT), "why": STR, "about_not_shown": STR},
             ["id", "line", "w0", "w1", "about", "show", "move", "from", "say", "why"])
CAPTION_TITLE = STR | {"maxLength": CAPTION_MAX}
CAPTION = {"oneOf": [CAPTION_TITLE, obj({"title": CAPTION_TITLE, "by": {"type": "string", "maxLength": CAPTION_BY_MAX}})]}
SCHEMA = obj({"schema": {"const": "bti.visual/1"}, "made_from": obj({"narration": STR, "timing": STR}),
              "cast": array(CAST), "heads": array(STR) | {"uniqueItems": True}, "wanted": array(WANTED),
              "visual_signature": {"type": "array", "items": {"enum": SIGNATURE_STYLES}, "minItems": 1, "maxItems": MAX_ANIMATIONS_PER_VIDEO},
              "animations": {"type": "array", "items": ANIMATION, "maxItems": MAX_ANIMATIONS_PER_VIDEO},
              "moments": array(MOMENT),
              "captions": {"type": "object", "additionalProperties": CAPTION}},
             ["schema", "made_from", "cast", "wanted", "moments"])
VALIDATOR = Draft202012Validator(SCHEMA)
