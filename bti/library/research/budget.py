"""The money and call counts of one research run.

Every paid call goes through `Ledger.before(api)` (raises `BudgetStop` when the call would pass a count or the dollar cap) and
`Ledger.after(api, raw)` (adds what it cost: the `X-YDC-Usage` header when You.com sends one, else the price table). A 402 or an
out-of-money body stops the run with `spend_cap` and is never retried.
"""
from __future__ import annotations

from bti.media import youcom

COUNT_KEYS = {"index_search": "max_searches", "extract": "max_extracts", "deep_research": "max_research"}


class BudgetStop(Exception):
    """A paid call that may not be made. code: `research_budget` (a count or the run's dollar cap) or `spend_cap` (You.com's account)."""

    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


class Ledger:
    def __init__(self, cfg: dict, state: dict | None = None):
        self.cfg = cfg
        state = state or {}
        self.counts = {k: int((state.get("counts") or {}).get(k, 0)) for k in COUNT_KEYS}
        self.dollars = float(state.get("dollars") or 0.0)
        self.calls: list[dict] = list(state.get("calls") or [])

    def price(self, api: str) -> float:
        return float(self.cfg["prices_usd"].get(api, 0.0))

    def left(self, api: str) -> int:
        return max(0, int(self.cfg[COUNT_KEYS[api]]) - self.counts[api])

    def before(self, api: str) -> None:
        if api not in COUNT_KEYS:
            raise ValueError(api)
        if self.left(api) <= 0:
            raise BudgetStop("research_budget", f"the run may make at most {self.cfg[COUNT_KEYS[api]]} {api} calls")
        if self.dollars + self.price(api) > float(self.cfg["cap_usd"]) + 1e-9:
            raise BudgetStop("research_budget", f"the next call would pass the run's cap of ${self.cfg['cap_usd']:.2f} "
                                                f"(spent ${self.dollars:.3f})")

    def after(self, api: str, raw: youcom.RawCall, note: str = "") -> float:
        """Count the call and its cost; a refused call still counts (it may have been billed) but costs nothing unless You.com says so.
        Raises BudgetStop("spend_cap") when You.com says the money ran out."""
        header = youcom.usage_dollars(raw)
        cost = header if header is not None else (self.price(api) if raw.ok else 0.0)
        self.counts[api] += 1
        self.dollars = round(self.dollars + cost, 6)
        self.calls.append({"api": api, "ok": raw.ok, "status": raw.status_code, "cost": round(cost, 6),
                           "cost_from": "header" if header is not None else "price_table", "note": note[:200]})
        if youcom.out_of_money(raw):
            raise BudgetStop("spend_cap", "You.com says the account's money or spending cap ran out (HTTP %s); "
                                          "the run stops and is not retried" % (raw.status_code or "?"))
        return cost

    def over_budget(self) -> bool:
        return self.dollars >= float(self.cfg["budget_usd"]) - 1e-9

    def state(self) -> dict:
        return {"counts": dict(self.counts), "dollars": round(self.dollars, 6), "calls": list(self.calls),
                "budget_usd": self.cfg["budget_usd"], "cap_usd": self.cfg["cap_usd"]}


def estimate(cfg: dict) -> dict:
    """What a run is planned to cost (shown before the owner confirms): the planned calls at the price table, and the hard cap."""
    p = cfg["prices_usd"]
    planned = (cfg["gate_searches"] + 1 + cfg["page_searches"]) * p["index_search"] + cfg["page_extracts"] * p["extract"] \
        + cfg["max_research"] * p["deep_research"]
    return {"planned_usd": round(min(planned, cfg["cap_usd"]), 3), "budget_usd": cfg["budget_usd"], "cap_usd": cfg["cap_usd"]}
