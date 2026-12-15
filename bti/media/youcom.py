# Copied from comic-book-pipeline/stages/research_scout/youcom.py (read-only source).
# Changes: User-Agent is generic (the WAF 403s the default Python-urllib UA; it names no person and no project); added strict()
# and is_live. The key comes ONLY from the YDC_API_KEY environment variable; no .env is read.
"""Small, auditable You.com HTTP boundary for the Stage 1 research scout."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
import socket
from collections.abc import Mapping
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

from . import http                # `http.USER_AGENT`: the one generic client string of every outside request
from .safety import refuse_if_real_models_off

RESEARCH_API = "https://api.you.com/v1/research"
SEARCH_API = "https://api.you.com/v1/search"
INDEX_SEARCH_API = "https://ydc-index.io/v1/search"     # the newer search: full-page text, site boosts and exclusions
EXTRACT_API = "https://ydc-index.io/v1/extract"          # one page's full text
USAGE_HEADER = "X-YDC-Usage"                              # the call's cost, when You.com sends it (not seen in a real answer yet)
OUT_OF_MONEY = ("budget_exceeded", "spend_cap_exceeded", "insufficient_credits", "payment_required")
_DEFAULT_TIMEOUT = 1800
MAX_RESEARCH_PROMPT_CHARS = 40_000
MAX_ERROR_BODY_CHARS = 2_000


@dataclass(frozen=True)
class RawCall:
    """The complete result of one upstream call, before candidate parsing."""

    api: str = ""
    payload: Any = None
    error: str | None = None
    status_code: int | None = None
    response_text: str | None = None
    headers: Mapping[str, str] | None = None

    @classmethod
    def empty(cls) -> "RawCall":
        return cls(payload={})

    @property
    def ok(self) -> bool:
        return self.error is None


class YouComClient:
    """Call Research for general scouting and Web Search for specific evidence."""

    is_live = True  # spends money; bti.media.research refuses to use it unless live=True

    def __init__(self, api_key: str | None = None, *, timeout: float = _DEFAULT_TIMEOUT, opener=None):
        self.api_key = api_key if api_key is not None else os.environ.get("YDC_API_KEY", "").strip()
        self.timeout = timeout
        self.opener = opener         # tests inject a fake transport here; None means the real one (and the A7 switch applies)

    def research(
        self,
        prompt: str,
        schema: dict[str, Any],
        profile: Mapping[str, Any] | None,
        *,
        effort: str = "standard",
    ) -> RawCall:
        if len(prompt) > MAX_RESEARCH_PROMPT_CHARS:
            raise ValueError(
                f"You.com Research prompt is {len(prompt):,} characters; "
                f"maximum is {MAX_RESEARCH_PROMPT_CHARS:,}."
            )
        body = {
            "input": prompt,
            "research_effort": effort,
            "source_control": {"include_domains": _domains(profile)},
            "output_schema": schema,
        }
        return self._post_json(RESEARCH_API, "research", body)

    def search(self, query: str, profile: Mapping[str, Any] | None) -> RawCall:
        params: list[tuple[str, str]] = [
            ("query", compact_search_query(query)),
            ("count", "8"),
            ("livecrawl", "all"),
            ("livecrawl_formats", "markdown"),
        ]
        domains = _domains(profile)
        params.extend(("include_domains", domain) for domain in domains)
        url = f"{SEARCH_API}?{urllib.parse.urlencode(params)}"
        return self._get_json(url, "search")

    def index_search(self, query: str, *, count: int = 6, crawl_timeout: int = 20, boost: list[str] | tuple[str, ...] = (),
                     exclude: list[str] | tuple[str, ...] = (), full_page: bool = True) -> RawCall:
        """The newer search (POST ydc-index.io/v1/search), as the bodies that worked in the owner's test: a few results, each with the whole
        page as markdown when `full_page`, preferring the `boost` sites and never the `exclude` ones."""
        body: dict[str, Any] = {"query": compact_search_query(query), "count": int(count), "crawl_timeout": int(crawl_timeout)}
        if boost:
            body["boost_domains"] = [str(d) for d in boost]
        if exclude:
            body["exclude_domains"] = [str(d) for d in exclude]
        if full_page:
            body["extraction"] = {"extraction_mode": "full_page", "extraction_source": "blend",
                                  "full_page": {"extraction_formats": ["markdown"]}}
        return self._post_json(INDEX_SEARCH_API, "index_search", body)

    def extract(self, url: str) -> RawCall:
        """One page's full text (POST ydc-index.io/v1/extract)."""
        return self._post_json(EXTRACT_API, "extract", {"url": str(url), "extraction_source": "blend"})

    def deep_research(self, prompt: str, *, effort: str = "deep", boost: list[str] | tuple[str, ...] = (),
                      exclude: list[str] | tuple[str, ...] = ()) -> RawCall:
        """A research call that answers in prose (no output schema), steered to and away from sites."""
        if len(prompt) > MAX_RESEARCH_PROMPT_CHARS:
            raise ValueError(f"You.com Research prompt is {len(prompt):,} characters; maximum is {MAX_RESEARCH_PROMPT_CHARS:,}.")
        control: dict[str, Any] = {}
        if boost:
            control["boost_domains"] = [str(d) for d in boost]
        if exclude:
            control["exclude_domains"] = [str(d) for d in exclude]
        body: dict[str, Any] = {"input": prompt, "research_effort": effort}
        if control:
            body["source_control"] = control
        return self._post_json(RESEARCH_API, "deep_research", body)

    def _post_json(self, url: str, api: str, body: dict[str, Any]) -> RawCall:
        request = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            method="POST",
            headers=self._headers(content_type=True),
        )
        return self._call(request, api)

    def _get_json(self, url: str, api: str) -> RawCall:
        request = urllib.request.Request(url, method="GET", headers=self._headers())
        return self._call(request, api)

    def _call(self, request: urllib.request.Request, api: str) -> RawCall:
        if not self.api_key:
            return RawCall(api=api, payload={}, error="YDC_API_KEY is not set")
        opener = self.opener
        if opener is None:               # a real, paid request would start here (A7 safety switch)
            refuse_if_real_models_off("You.com")
            opener = urllib.request.urlopen
        try:
            with opener(request, timeout=self.timeout) as response:
                return _decode_response(api, response)
        except urllib.error.HTTPError as exc:
            return _error_response(api, exc, status_code=exc.code)
        except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
            return RawCall(api=api, payload={}, error=f"request failed: {exc.__class__.__name__}")

    def _headers(self, *, content_type: bool = False) -> dict[str, str]:
        headers = {
            "X-API-Key": self.api_key,
            "User-Agent": http.USER_AGENT,
            "Accept": "application/json",
        }
        if content_type:
            headers["Content-Type"] = "application/json"
        return headers


def compact_search_query(text: str) -> str:
    """Normalize a query to the policy's 45-word and 360-character limits."""

    words = str(text).split()
    selected: list[str] = []
    for word in words:
        if len(selected) >= 45:
            break
        candidate = " ".join((*selected, word))
        if len(candidate) > 360:
            break
        selected.append(word)
    if not selected and words:
        return words[0][:360]
    return " ".join(selected)


def _domains(profile: Mapping[str, Any] | None) -> list[str]:
    if not profile:
        return []
    domains = profile.get("domains", profile.get("include_domains", []))
    if isinstance(domains, str):
        return [domains]
    if not isinstance(domains, (list, tuple)):
        return []
    return [str(domain) for domain in domains if str(domain)]


def _decode_response(api: str, response: Any) -> RawCall:
    body = response.read()
    text = body.decode("utf-8", errors="replace") if isinstance(body, bytes) else str(body)
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return RawCall(api=api, payload=text, error="response was not valid JSON", response_text=text)
    return RawCall(
        api=api,
        payload=payload,
        status_code=getattr(response, "status", None),
        response_text=text,
        headers=_headers_of(response),
    )


def _headers_of(obj: Any) -> dict[str, str]:
    headers = getattr(obj, "headers", None)
    try:
        return {str(k): str(v) for k, v in headers.items()} if headers is not None else {}
    except (AttributeError, TypeError):
        return {}


def usage_dollars(raw: RawCall) -> float | None:
    """The call's cost in dollars from the `X-YDC-Usage` header, when it is there and reads as a cost; else None (use the price table).
    The header's shape is not confirmed, so a plain number, `{"cost": n}`, `{"usd": n}` and `cost=n` are all read."""
    headers = {k.lower(): v for k, v in (raw.headers or {}).items()}
    value = headers.get(USAGE_HEADER.lower())
    if not value:
        return None
    value = value.strip()
    try:
        number = float(value)
    except ValueError:
        number = None
        try:
            data = json.loads(value)
        except ValueError:
            data = None
        if isinstance(data, dict):
            for key in ("cost", "usd", "cost_usd", "dollars", "amount"):
                if isinstance(data.get(key), (int, float)):
                    number = float(data[key])
                    break
        if number is None:
            import re
            m = re.search(r"(?:cost|usd)\s*[=:]\s*\$?([0-9]+(?:\.[0-9]+)?)", value, re.I)
            number = float(m.group(1)) if m else None
    return number if number is not None and 0 <= number < 100 else None


def out_of_money(raw: RawCall) -> bool:
    """True when You.com refused because the account's money or spending cap ran out (402, or a body that says so): stop, never retry."""
    if raw.ok:
        return False
    if raw.status_code == 402:
        return True
    text = (raw.response_text or "") + " " + (json.dumps(raw.payload) if isinstance(raw.payload, (dict, list)) else str(raw.payload or ""))
    return any(word in text.lower() for word in OUT_OF_MONEY)


def _error_response(api: str, error: urllib.error.HTTPError, *, status_code: int) -> RawCall:
    try:
        body = error.read()
        text = body.decode("utf-8", errors="replace") if isinstance(body, bytes) else str(body)
    except OSError:
        text = ""
    # Some 422 responses echo the full prompt. Keep diagnostics bounded in
    # both response_text and the structured payload so audit serialization
    # cannot persist the echoed request.
    if len(text) > MAX_ERROR_BODY_CHARS:
        payload: Any = {
            "error_body_prefix": text[:MAX_ERROR_BODY_CHARS],
            "original_chars": len(text),
            "truncated": True,
        }
    else:
        try:
            payload = json.loads(text) if text else {}
        except (TypeError, ValueError):
            payload = text
    return RawCall(
        api=api,
        payload=payload,
        error=f"HTTP {status_code}",
        status_code=status_code,
        response_text=text[:MAX_ERROR_BODY_CHARS],
        headers=_headers_of(error),
    )


def strict(props: dict[str, Any]) -> dict[str, Any]:
    """OpenAI-strict object schema, as You.com validates: additionalProperties false and
    every property listed in `required`."""
    return {"type": "object", "additionalProperties": False,
            "properties": props, "required": list(props)}
