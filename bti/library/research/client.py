"""The research job's web: the three You.com calls of brief 2 (search with full pages, Extract, one deep Research), each behind the owner's
web switch, the safety switch, the run's ledger and the blocked hosts. Nothing else in the job reaches the web for text."""
from __future__ import annotations

from bti.media import youcom
from bti.media.errors import RealModelsOff
from bti.picks import websettings
from bti.script import env as script_env

from . import pages as P
from .budget import BudgetStop, Ledger


class WebStop(Exception):
    """The web may not be used now: `web_off` (the owner's switch), `web_no_key`, `real_models_off` (the safety switch)."""

    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code, self.detail = code, detail


class Web:
    def __init__(self, ledger: Ledger, cfg: dict, sites: dict, blocked: tuple[str, ...], *, client=None, log=None, switch=None):
        self.ledger, self.cfg, self.sites, self.blocked = ledger, cfg, sites, blocked
        self.client = client if client is not None else youcom.YouComClient(api_key=(script_env.get_key("YDC_API_KEY") or "").strip(),
                                                                          timeout=180)
        self.log = log or (lambda text: None)
        self.switch = switch or websettings.enabled
        self.left_out: list[dict] = []          # pages of a blocked host: never read

    def _guard(self, api: str) -> None:
        if not self.switch():
            raise WebStop("web_off", "The web search is off (the owner's switch on the settings page).")
        self.ledger.before(api)

    def _call(self, api: str, fn, note: str) -> youcom.RawCall:
        self._guard(api)
        try:
            raw = fn()
        except RealModelsOff as e:
            raise WebStop("real_models_off", str(e))
        if not raw.ok and raw.error and "YDC_API_KEY is not set" in raw.error:
            raise WebStop("web_no_key", "YDC_API_KEY is not set on this machine: the research cannot read the web.")
        self.ledger.after(api, raw, note)             # raises BudgetStop("spend_cap") when the money ran out
        if not raw.ok:
            self.log(f"{api} failed ({raw.error}): {note[:120]}")
        return raw

    def _keep(self, page: dict) -> bool:
        hit = P.blocked(page["url"], self.blocked)
        if hit:
            self.left_out.append({"url": page["url"], "why": f"blocked host ({hit})"})
            return False
        return True

    def search(self, query: str, *, boost_extra: list[str] | tuple[str, ...] = ()) -> list[dict]:
        boost = list(dict.fromkeys([*boost_extra, *self.sites.get("boost", [])]))
        raw = self._call("index_search", lambda: self.client.index_search(
            query, count=self.cfg["search_count"], crawl_timeout=self.cfg["crawl_timeout"], boost=boost, exclude=self.sites.get("exclude", [])),
            f"search: {query}")
        if not raw.ok:
            return []
        found = P.from_search(raw.payload, via=f"search: {query}", max_chars=self.cfg["page_chars"])
        return [p for p in found if self._keep(p)]

    def extract(self, url: str) -> dict | None:
        url = P.norm_url(url)
        hit = P.blocked(url, self.blocked)
        if hit:
            self.left_out.append({"url": url, "why": f"blocked host ({hit})"})
            return None
        raw = self._call("extract", lambda: self.client.extract(url), f"extract: {url}")
        if not raw.ok:
            return None
        page = P.from_extract(raw.payload, url, via=f"extract: {url}", max_chars=self.cfg["page_chars"])
        return page if page and self._keep(page) else None

    def overview(self, prompt: str, *, boost_extra: list[str] | tuple[str, ...] = ()) -> dict:
        boost = list(dict.fromkeys([*boost_extra, *self.sites.get("boost", [])]))
        raw = self._call("deep_research", lambda: self.client.deep_research(prompt, boost=boost, exclude=self.sites.get("exclude", [])),
                         "deep research")
        out = raw.payload.get("output") if raw.ok and isinstance(raw.payload, dict) else None
        if not isinstance(out, dict):
            return {"ok": False, "error": raw.error or "no answer", "content": "", "sources": []}
        sources = []
        for s in out.get("sources") or []:
            if isinstance(s, dict) and s.get("url"):
                sources.append({"url": P.norm_url(s["url"]), "title": str(s.get("title") or "")[:300]})
        return {"ok": True, "content": str(out.get("content") or ""), "sources": sources}


__all__ = ["Web", "WebStop", "BudgetStop"]
