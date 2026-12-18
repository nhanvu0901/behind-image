"""The You.com calls of the research job (fake transport only: nothing leaves the machine) and its money accounting."""
import io
import json
import os
import urllib.error

import pytest

from bti.library.research import budget, settings
from bti.library.research.client import Web
from bti.media import youcom
from bti.media.errors import RealModelsOff

BODIES = None


class Resp:
    def __init__(self, payload, status=200, headers=None):
        self._b = json.dumps(payload).encode()
        self.status = status
        self.headers = headers or {}

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def recorder(answer):
    calls = []

    def opener(req, timeout=None):
        calls.append({"url": req.full_url, "method": req.get_method(), "body": json.loads(req.data) if req.data else None,
                      "headers": dict(req.header_items())})
        a = answer(req) if callable(answer) else answer
        if isinstance(a, Exception):
            raise a
        return a
    return opener, calls


def test_the_new_search_posts_the_body_that_worked_in_the_owners_test():
    opener, calls = recorder(Resp({"results": {"web": []}}))
    c = youcom.YouComClient("k", opener=opener)
    raw = c.index_search("Briton Riviere Daniel", count=6, crawl_timeout=20, boost=["artuk.org"], exclude=["etsy.com"])
    assert raw.ok
    call = calls[0]
    assert call["method"] == "POST" and call["url"] == "https://ydc-index.io/v1/search"
    assert call["body"] == {"query": "Briton Riviere Daniel", "count": 6, "crawl_timeout": 20, "boost_domains": ["artuk.org"],
                            "exclude_domains": ["etsy.com"],
                            "extraction": {"extraction_mode": "full_page", "extraction_source": "blend",
                                           "full_page": {"extraction_formats": ["markdown"]}}}
    assert call["headers"]["X-api-key"] == "k"


def test_extract_and_research_without_a_schema():
    opener, calls = recorder(Resp({"output": {"content": "x", "sources": []}}))
    c = youcom.YouComClient("k", opener=opener)
    c.extract("https://example.org/a")
    c.deep_research("Write about one painting.", boost=["tate.org.uk"], exclude=["etsy.com"])
    assert calls[0]["url"] == "https://ydc-index.io/v1/extract"
    assert calls[0]["body"] == {"url": "https://example.org/a", "extraction_source": "blend"}
    body = calls[1]["body"]
    assert calls[1]["url"] == "https://api.you.com/v1/research"
    assert body == {"input": "Write about one painting.", "research_effort": "deep",
                    "source_control": {"boost_domains": ["tate.org.uk"], "exclude_domains": ["etsy.com"]}}
    assert "output_schema" not in body


def test_the_usage_header_is_read_when_it_is_there():
    assert youcom.usage_dollars(youcom.RawCall(headers={"X-YDC-Usage": "0.0075"})) == 0.0075
    assert youcom.usage_dollars(youcom.RawCall(headers={"x-ydc-usage": '{"cost": 0.1}'})) == 0.1
    assert youcom.usage_dollars(youcom.RawCall(headers={"X-YDC-Usage": "cost=0.002; calls=1"})) == 0.002
    assert youcom.usage_dollars(youcom.RawCall(headers={})) is None
    assert youcom.usage_dollars(youcom.RawCall(headers={"X-YDC-Usage": "nonsense"})) is None


def test_402_and_a_spend_cap_body_are_out_of_money():
    err = urllib.error.HTTPError("u", 402, "Payment Required", {}, io.BytesIO(b'{"error":"payment required"}'))
    opener, _ = recorder(err)
    raw = youcom.YouComClient("k", opener=opener).index_search("q")
    assert raw.status_code == 402 and youcom.out_of_money(raw)
    capped = youcom.RawCall(error="HTTP 429", status_code=429, response_text='{"code":"spend_cap_exceeded"}')
    assert youcom.out_of_money(capped)
    assert not youcom.out_of_money(youcom.RawCall(error="HTTP 500", status_code=500, response_text="oops"))
    assert not youcom.out_of_money(youcom.RawCall(payload={}))


def test_the_safety_switch_refuses_every_new_call(monkeypatch):
    monkeypatch.setenv("BTI_NO_REAL_MODELS", "1")
    c = youcom.YouComClient("k")             # no fake transport: a real call would start
    for call in (lambda: c.index_search("q"), lambda: c.extract("https://example.org"), lambda: c.deep_research("p")):
        with pytest.raises(RealModelsOff):
            call()


def cfg(**over):
    c = settings.settings()
    c.update(over)
    return c


@pytest.mark.parametrize("process_key,file_key,expected", [
    (None, "test-file-key", "test-file-key"),
    ("test-process-key", "test-file-key", "test-process-key"),
    (None, None, ""),
])
def test_the_research_client_reads_the_key(process_key, file_key, expected, monkeypatch, tmp_path):
    env_file = tmp_path / "research.env"
    if file_key is not None:
        env_file.write_text(f"YDC_API_KEY={file_key}\n")
    monkeypatch.setenv("BTI_ENV_FILE", str(env_file))
    monkeypatch.delenv("YDC_API_KEY", raising=False)
    if process_key is not None:
        monkeypatch.setenv("YDC_API_KEY", process_key)

    conf = cfg()
    web = Web(budget.Ledger(conf), conf, {}, ())
    assert web.client.api_key == expected
    assert web.client.timeout == 180
    assert os.environ.get("YDC_API_KEY") == process_key


def test_the_ledger_counts_prices_and_stops_at_the_counts_and_the_cap():
    led = budget.Ledger(cfg(max_searches=2, cap_usd=1.0))
    ok = youcom.RawCall(payload={})
    for _ in range(2):
        led.before("index_search")
        led.after("index_search", ok)
    assert led.counts["index_search"] == 2 and abs(led.dollars - 2 * led.price("index_search")) < 1e-9
    assert led.calls[0]["cost_from"] == "price_table"
    with pytest.raises(budget.BudgetStop) as e:
        led.before("index_search")
    assert e.value.code == "research_budget"
    led2 = budget.Ledger(cfg(cap_usd=0.05))
    with pytest.raises(budget.BudgetStop) as e:
        led2.before("deep_research")         # $0.10 would pass the cap
    assert e.value.code == "research_budget"


def test_the_header_beats_the_price_table_and_out_of_money_stops():
    led = budget.Ledger(cfg())
    led.after("extract", youcom.RawCall(payload={}, headers={"X-YDC-Usage": "0.004"}))
    assert led.dollars == 0.004 and led.calls[-1]["cost_from"] == "header"
    with pytest.raises(budget.BudgetStop) as e:
        led.after("index_search", youcom.RawCall(error="HTTP 402", status_code=402))
    assert e.value.code == "spend_cap"
    assert led.counts["index_search"] == 1


def test_a_ledger_comes_back_from_its_state():
    led = budget.Ledger(cfg())
    led.after("index_search", youcom.RawCall(payload={}))
    again = budget.Ledger(cfg(), led.state())
    assert again.counts == led.counts and again.dollars == led.dollars and len(again.calls) == 1


def test_the_config_files_are_read_and_a_bad_value_keeps_the_default(monkeypatch, tmp_path):
    (tmp_path / "research.json").write_text(json.dumps({"cap_usd": 2, "max_searches": "many", "prices_usd": {"extract": 0.002, "x": -1}}))
    (tmp_path / "research_sites.json").write_text(json.dumps({"boost": ["https://Tate.org.uk/", "tate.org.uk"], "exclude": ["etsy.com", "a b"]}))
    monkeypatch.setattr(settings, "CONFIG", tmp_path)
    s = settings.settings()
    assert s["cap_usd"] == 2.0 and s["max_searches"] == 12 and s["prices_usd"]["extract"] == 0.002
    assert settings.sites() == {"boost": ["tate.org.uk"], "exclude": ["etsy.com"]}
    assert "etsy.com" in settings.blocked() and "alamy.com" in settings.blocked()


@pytest.mark.parametrize("value,expected", [(True, True), (False, False), (1, False), ("true", False)])
def test_stop_on_nudity_is_a_boolean_setting(monkeypatch, tmp_path, value, expected):
    (tmp_path / "research.json").write_text(json.dumps({"stop_on_nudity": value}))
    monkeypatch.setattr(settings, "CONFIG", tmp_path)
    assert settings.settings()["stop_on_nudity"] is expected


def test_the_shipped_config_plans_about_twenty_cents_under_a_one_dollar_cap():
    s = settings.settings()
    est = budget.estimate(s)
    assert s["cap_usd"] == 1.0 and s["budget_usd"] == 0.2
    assert 0.10 <= est["planned_usd"] <= 0.30
    assert "grokipedia.com" in settings.sites()["exclude"] and "artuk.org" in settings.sites()["boost"]
