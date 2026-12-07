"""Grounding rules for Ask answers and the optional language-model boundary (fake providers only:
no network, no credentials)."""

from __future__ import annotations

import json
import os
from decimal import Decimal
from typing import Any

import pytest

from axiom.api import llm as llm_mod
from axiom.api.grounding import Claims, redact, substitute, tokens, unsupported
from axiom.api.llm import LLMBoundary, LLMConfigError, from_env


def claims() -> Claims:
    cz = Claims(source="ledger:practice", evidence="SIMULATED", as_of="2026-01-06T22:00:00+00:00")
    cz.money("Portfolio value", Decimal("2013.2"), "CAD", "valuation", "account-v3@x")
    cz.pct("US weight", "0.57", "valuation", "account-v3@x")
    cz.ident("Decision record", "dec-0123456789ab", "decision")
    cz.date("Date of the decision", "2026-01-06", "decision", "dec-0123456789ab")
    return cz


def test_claim_displays_and_dedupe():
    cz = claims()
    assert [c.display for c in cz.items] == ["CAD 2,013.20", "57.0%", "dec-0123456789ab", "2026-01-06"]
    assert cz.pct("US weight", "0.57", "valuation", "account-v3@x") == "57.0%"
    assert len(cz.items) == 4  # the same fact twice is one claim
    assert cz.money("Change", "-9.2", "CAD", "valuation", "x", signed=True) == "CAD -9.20"


def test_unsupported_finds_every_unclaimed_number_date_and_id():
    cz = claims()
    ok = "Worth CAD 2,013.20 with 57.0% in US funds (decision dec-0123456789ab on 2026-01-06)."
    assert unsupported(ok, cz.items) == []
    bad = "Worth CAD 2,013.21, 58% US, order ord-aaaaaaaaaaaa, on 2026-01-07 at 16:00."
    assert unsupported(bad, cz.items) == sorted(
        ["n:2013.21", "n:58%", "id:ord-aaaaaaaaaaaa", "dt:2026-01-07", "tm:16:00"])
    assert tokens("model fixture-momentum-v1 and rule:drift-rebalance-v1") == set()  # names


def test_substitute_accepts_markers_only():
    cz = claims()
    assert substitute("Your practice portfolio is [c1], with [c2] in the US fund.", cz.items) == (
        "Your practice portfolio is CAD 2,013.20, with 57.0% in the US fund.")
    for text in ("Worth [c1], about 2000 dollars.", "See [c9].", "See dec-0123456789ab [c1].",
                 "Details at https://example.com [c1]", "", "x" * 1300):
        assert substitute(text, cz.items) is None, text


def test_redact_removes_contact_details_and_long_numbers():
    t = redact("I'm ada@example.com, call 416-555-0199, account 12345678, see https://x.io/a")
    assert "ada@" not in t and "555" not in t and "12345678" not in t and "x.io" not in t
    assert "[email]" in t and "[number]" in t and "[link]" in t


class FakeProvider:
    name, model = "fake", "fake-model-1"

    def __init__(self, *replies: Any) -> None:
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    def complete_json(self, system: str, user: str, schema: dict[str, object],
                      max_tokens: int) -> tuple[dict[str, Any] | None, str]:
        self.calls.append({"system": system, "user": user, "schema": schema})
        r = self.replies.pop(0) if self.replies else None
        if isinstance(r, Exception):
            raise r
        return r, "fake-model-1-served"


def intent(flow: str, **kw: Any) -> dict[str, Any]:
    return {"flow": flow, "us_percent": None, "canada_percent": None, "band_points": None,
            "use_current_mix": False, "sessions": None} | kw


def test_off_by_default_and_config_fails_closed():
    b = from_env({})
    assert not b.enabled and b.status()["enabled"] is False and b.translate("hello") is None
    for env in ({"FOLDMARK_LLM_PROVIDER": "other"}, {"FOLDMARK_LLM_SHARE": "everything"},
                {"FOLDMARK_LLM_PROVIDER": "anthropic", "FOLDMARK_LLM_TIMEOUT_SECONDS": "abc"},
                {"FOLDMARK_LLM_PROVIDER": "anthropic", "FOLDMARK_LLM_TIMEOUT_SECONDS": "999"}):
        with pytest.raises(LLMConfigError):
            from_env(env)


def test_translation_is_schema_checked_and_numbers_must_be_the_users():
    msg = "I'd like roughly 60 in the American fund and 40 in the Canadian one"
    t = LLMBoundary(FakeProvider(intent("KEEP_MIX", us_percent=60, canada_percent=40))).translate(msg)
    assert t is not None and t.intent.kind == "DRAFT_DRIFT_RULE" and t.model == "fake-model-1-served"
    assert t.intent.params["target_weight"] == "0.60" and t.intent.params["ca_weight"] == "0.40"
    assert t.intent.params["upper_band"] == "0.65" and not t.intent.problems
    # a number the user never wrote is refused
    b = LLMBoundary(FakeProvider(intent("KEEP_MIX", us_percent=70)))
    assert b.translate(msg) is None and b.log[-1]["rejected"] == "number not in the user's message"
    # schema violations: an extra field, a wrong type, an unknown flow
    for bad in (intent("SCAN") | {"order": "buy"}, intent("SCAN", sessions="5"),
                intent("SUBMIT_ORDER")):
        b = LLMBoundary(FakeProvider(bad))
        assert b.translate("anything at all") is None and b.log[-1]["rejected"] == "schema"
    # the same validation as typed text: an out-of-range target becomes a problem, not a draft
    t = LLMBoundary(FakeProvider(intent("KEEP_MIX", us_percent=99))).translate("about 99 in the US")
    assert t is not None and t.intent.problems


def test_provider_failures_and_declines_fall_back():
    b = LLMBoundary(FakeProvider(TimeoutError("slow")))
    assert b.translate("something odd") is None and b.log[-1]["error"] == "TimeoutError"
    assert LLMBoundary(FakeProvider(None)).translate("something odd") is None  # declined
    assert LLMBoundary(FakeProvider(intent("UNSUPPORTED"))).translate("something odd") is None


def test_only_the_redacted_message_is_sent_by_default():
    p = FakeProvider(intent("PORTFOLIO"))
    b = LLMBoundary(p)
    b.translate("hi it's ada@example.com, acct 12345678, how am I doing?")
    sent = p.calls[0]["user"]
    assert "ada@" not in sent and "12345678" not in sent and sent.startswith("<message>")
    assert b.phrasing is False and b.phrase("q", claims().items) == (None, None)
    assert len(p.calls) == 1  # phrasing never runs without share=claims


def test_phrasing_shares_claim_labels_and_displays_only():
    p = FakeProvider({"text": "Your practice portfolio is worth [c1]."})
    out, served = LLMBoundary(p, share="claims").phrase("how much is it worth?", claims().items)
    assert out == "Your practice portfolio is worth CAD 2,013.20." and served == "fake-model-1-served"
    sent = json.loads(p.calls[0]["user"])
    assert set(sent) == {"question", "facts"}
    assert all(set(f) == {"marker", "fact", "value"} for f in sent["facts"])
    for bad in ({"text": "It is 2013 dollars."}, {"text": "See [c99]."}, {"nope": 1}, None):
        assert LLMBoundary(FakeProvider(bad), share="claims").phrase("q", claims().items)[0] is None


def test_audit_log_is_bounded():
    b = LLMBoundary(FakeProvider(*[None] * 80))
    for _ in range(80):
        b.translate("something odd")
    assert len(b.log) == llm_mod.LOG_LIMIT


class _Resp:
    def __init__(self, stop: str, text: str) -> None:
        self.stop_reason, self.model = stop, "served-model"
        self.content = [type("Block", (), {"type": "text", "text": text})()]


class _FakeSDK:
    def __init__(self, resp: _Resp) -> None:
        self.kw: dict[str, Any] = {}
        sdk = self

        class Messages:
            def create(self, **kw: Any) -> _Resp:
                sdk.kw = kw
                return resp

        self.beta = type("Beta", (), {"messages": Messages()})()


def test_anthropic_provider_request_shape_and_declines():
    sdk = _FakeSDK(_Resp("end_turn", json.dumps(intent("SCAN"))))
    p = llm_mod.AnthropicProvider("m-1", client=sdk)
    out, served = p.complete_json("sys", "<message>x</message>", llm_mod.INTENT_SCHEMA, 2048)
    assert out == intent("SCAN") and served == "served-model"
    kw = sdk.kw
    assert kw["model"] == "m-1" and kw["system"] == "sys" and kw["fallbacks"] == "default"
    assert kw["output_config"]["format"] == {"type": "json_schema", "schema": llm_mod.INTENT_SCHEMA}
    assert "tools" not in kw
    assert kw["messages"] == [{"role": "user", "content": "<message>x</message>"}]
    for resp in (_Resp("refusal", "{}"), _Resp("max_tokens", "{"), _Resp("end_turn", "not json")):
        sdk = _FakeSDK(resp)
        assert llm_mod.AnthropicProvider("m-1", client=sdk).complete_json("s", "u", {}, 10)[0] is None


def test_real_sdk_accepts_the_request(monkeypatch):
    """With the optional SDK installed, the exact request passes through its client to a mock
    transport: no network, a dummy key, and no real credential is read."""
    anthropic = pytest.importorskip("anthropic")
    httpx2 = pytest.importorskip("httpx2")
    for k in [k for k in os.environ if k.startswith("ANTHROPIC_")]:
        monkeypatch.delenv(k)
    seen: dict[str, Any] = {}

    def handler(request: Any) -> Any:
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        seen["beta"] = request.headers.get("anthropic-beta")
        return httpx2.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": "served-model",
            "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
            "content": [{"type": "text", "text": json.dumps(intent("PAUSE"))}]})

    client = anthropic.Anthropic(api_key="test-key", base_url="http://mock.invalid",
                                 http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
                                 max_retries=0)
    out, served = llm_mod.AnthropicProvider("m-1", client=client).complete_json(
        "sys", "<message>x</message>", llm_mod.INTENT_SCHEMA, 100)
    assert out == intent("PAUSE") and served == "served-model"
    assert seen["path"].endswith("/v1/messages") and "server-side-fallback" in (seen["beta"] or "")
    assert seen["body"]["fallbacks"] == "default" and "tools" not in seen["body"]
