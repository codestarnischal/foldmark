"""G1b order routing: tenant modes, the independent risk service, approvals, the outbox and
ledger, broker contract, shadow mode, and the hard default-off live capability."""

from __future__ import annotations

import ast
import sqlite3
from dataclasses import fields, replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from axiom.cli import main
from axiom.routing import drill
from axiom.routing.broker import CAPABILITY_MATRIX, PAPER_CAPABILITIES
from axiom.routing.contracts import Approval, OrderSheet, OrderType, TenantMode, TimeInForce
from axiom.routing.drill import ACCOUNT, T0, TENANT, Rig, live_ready_rig
from axiom.routing.modes import (
    DeploymentControls,
    OperatorAuthorization,
    issue_authorization,
    verify_authorization,
)
from axiom.routing.risk import RiskFacts
from axiom.security.signing import LocalMLDSA65Signer

SRC = Path(__file__).resolve().parents[2] / "src" / "axiom" / "routing"


@pytest.mark.parametrize("scenario", drill.SCENARIOS, ids=lambda s: s.name)
def test_drill_scenario(scenario: drill.Scenario, tmp_path: Path) -> None:
    assert scenario.run(tmp_path)


def test_cli_drill_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["routing", "drill"]) == 0
    out = capsys.readouterr().out
    assert f"{len(drill.SCENARIOS)}/{len(drill.SCENARIOS)} scenarios passed" in out


def _facts(r: Rig, sheet: OrderSheet) -> RiskFacts:
    return r.dispatcher.risk_facts(sheet, T0)


def test_risk_is_deterministic_and_journaled(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    s = r.sheet()
    f = _facts(r, s)
    a = r.risk.check(s, f, stage="create", now=T0)
    b = r.risk.check(s, f, stage="create", now=T0)
    assert a.decision_id == b.decision_id and a.vetoes == b.vetoes and a.allowed
    assert r.risk.journal.count() == 2  # every evaluation is kept, including repeats
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        r.risk.journal.conn.execute("UPDATE risk_decisions SET allowed=0")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        r.risk.journal.conn.execute("DELETE FROM risk_decisions")


def test_risk_reports_every_reason_not_only_the_first(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.initial_cash["CAD"] = Decimal("10.00")
    s = r.sheet(quantity="60")  # 6,060 CAD: above the order cap, the cash and the weight limit
    f = _facts(r, s)
    f = replace(f, controls=replace(f.controls, paused=True))
    d = r.risk.check(s, f, stage="dispatch", now=r.price_at + timedelta(days=5))
    assert {
        "ORDER_NOTIONAL",
        "INSUFFICIENT_CASH",
        "POSITION_WEIGHT",
        "PAUSED",
        "DATA_STALE",
        "PROPOSAL_EXPIRED",
    } <= set(d.codes)
    assert not d.allowed


def test_practice_needs_current_consent_or_an_approval(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    s = r.sheet()
    r.consent_version = 2  # the user changed the rule; consent to version 1 no longer applies
    assert "CONSENT_MISSING" in r.risk.check(s, _facts(r, s), stage="create", now=T0).codes
    r.consent_version = None
    assert "CONSENT_MISSING" in r.risk.check(s, _facts(r, s), stage="create", now=T0).codes
    r.approvals.approve(s, user="user-1", now=T0, channel="ui")
    assert r.risk.check(s, _facts(r, s), stage="create", now=T0).allowed


def test_fx_and_limit_price_checks(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    usd = replace(r.sheet(), currency="USD")
    f = _facts(r, usd)
    assert "FX_MISSING" in r.risk.check(usd, f, stage="create", now=T0).codes
    stale = replace(
        f,
        market=replace(f.market, fx_to_base=Decimal("1.38"), fx_observed_at=T0 - timedelta(days=6)),
    )
    assert "FX_STALE" in r.risk.check(usd, stale, stage="create", now=T0).codes
    far = r.sheet(order_type=OrderType.LIMIT, limit="120.00")
    assert "LIMIT_PRICE_BAND" in r.risk.check(far, _facts(r, far), stage="create", now=T0).codes
    r.price = Decimal("107")  # moved 7% since the proposal's reference price of 100
    moved = r.sheet()
    moved = replace(moved, reference_price=Decimal("100.00"))
    assert "PRICE_MOVED" in r.risk.check(moved, _facts(r, moved), stage="create", now=T0).codes


def test_sell_cannot_exceed_unreserved_holding(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.initial_positions = {"ins-001": Decimal("60")}
    a = r.sheet(side="SELL", quantity="40", proposal="p-a")
    assert r.dispatcher.create(a, T0).status.value == "NEW"
    b = r.sheet(side="SELL", quantity="30", proposal="p-b")  # 60 held, 40 reserved by a
    v = r.dispatcher.create(b, T0)
    assert "INSUFFICIENT_POSITION" in {c for c, _ in v.vetoes}


def test_sheet_digest_covers_every_field(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    s = r.sheet(order_type=OrderType.LIMIT, limit="100.50")
    changed = {
        "tenant": "t2",
        "account": "a2",
        "mode": TenantMode.LIVE_APPROVE,
        "instrument_id": "ins-009",
        "side": "SELL",
        "quantity": Decimal("11"),
        "order_type": OrderType.LIMIT,
        "limit_price": Decimal("100.51"),
        "time_in_force": TimeInForce.GTC,
        "currency": "USD",
        "expires_at": s.expires_at + timedelta(seconds=1),
        "model_id": "m2",
        "model_version": "2",
        "policy_version": "p2",
        "data_snapshot": "snap-2",
        "account_snapshot_version": 9,
        "proposal_id": "p-9",
        "reference_price": Decimal("100.01"),
        "rule_id": "rule-9",
        "rule_version": 9,
        "leg": 1,
    }
    assert {f.name for f in fields(OrderSheet)} == set(changed)
    for name, value in changed.items():
        if name == "order_type":
            continue  # already LIMIT; covered by limit_price
        other = replace(s, **{name: value})
        assert other.digest != s.digest, name
        assert other.client_order_id != s.client_order_id, name
    assert OrderSheet.from_body(s.body()) == s


def test_sheet_validation(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    s = r.sheet()
    with pytest.raises(ValueError):
        replace(s, quantity=Decimal("0"))
    with pytest.raises(ValueError):
        replace(s, order_type=OrderType.LIMIT, limit_price=None)
    with pytest.raises(ValueError):
        replace(s, limit_price=Decimal("1"))  # a market order has no limit price
    with pytest.raises(ValueError):
        replace(s, expires_at=s.expires_at.replace(tzinfo=None))
    with pytest.raises(ValueError):
        Approval(s.digest, TENANT, ACCOUNT, "u", T0, T0, None, channel="chat")


def test_deployment_capability_is_an_exact_opt_in() -> None:
    assert not DeploymentControls().live_order_capability
    assert not DeploymentControls.from_env({}).live_order_capability
    assert DeploymentControls.from_env(
        {"FOLDMARK_LIVE_ORDER_CAPABILITY": "enabled"}
    ).live_order_capability
    for v in ("true", "1", "TRUE", "Enabled", "enabled\n", ""):
        assert not DeploymentControls.from_env(
            {"FOLDMARK_LIVE_ORDER_CAPABILITY": v}
        ).live_order_capability


def test_repository_configs_do_not_enable_live_orders() -> None:
    root = Path(__file__).resolve().parents[2]
    offenders = []
    for path in root.rglob("*"):
        if (
            path.is_file()
            and path.suffix in {".yaml", ".yml", ".toml", ".env", ".json", ".tf", ".tfvars", ".sh"}
            and ".venv" not in path.parts
            and "node_modules" not in path.parts
        ):
            text = path.read_text(errors="ignore")
            if "FOLDMARK_LIVE_ORDER_CAPABILITY" in text and "enabled" in text:
                offenders.append(str(path.relative_to(root)))
    assert offenders == []


def test_operator_authorization_verification() -> None:
    op = LocalMLDSA65Signer()
    fields_ = {
        "authorization_id": "a-1",
        "operator": "op",
        "tenant": TENANT,
        "account": ACCOUNT,
        "broker": "b",
        "environment": "drill",
        "max_order_notional_base": "1000",
        "issued_at": T0.isoformat(),
        "expires_at": (T0 + timedelta(days=1)).isoformat(),
    }
    auth = issue_authorization(op, **fields_)
    pins = (op.public_key_pem(),)
    ok = {"tenant": TENANT, "account": ACCOUNT, "broker": "b", "environment": "drill"}
    assert verify_authorization(auth, pins, now=T0, **ok) == []
    assert (
        verify_authorization(OperatorAuthorization.from_json(auth.to_json()), pins, now=T0, **ok)
        == []
    )
    forged = replace(auth, max_order_notional_base="1000000")
    assert verify_authorization(forged, pins, now=T0, **ok) == [
        "authorization signature does not verify"
    ]
    assert verify_authorization(auth, (), now=T0, **ok)[0].endswith("is not a pinned operator key")
    assert "authorization not yet valid" in verify_authorization(
        auth, pins, now=T0 - timedelta(seconds=1), **ok
    )
    assert "authorization expired" in verify_authorization(
        auth, pins, now=T0 + timedelta(days=1), **ok
    )
    gaps = verify_authorization(auth, pins, now=T0, order_value_base=Decimal("1000.01"), **ok)
    assert gaps == ["order value 1000.01 exceeds the authorized 1000"]
    assert verify_authorization(None, pins, now=T0, **ok) == ["no operator authorization"]


def test_capability_gaps() -> None:
    r_sheet = replace(_plain_sheet(), quantity=Decimal("1.5"), currency="EUR")
    gaps = PAPER_CAPABILITIES.supports(r_sheet, "OPTION")
    assert any("fractional" in g for g in gaps)
    assert any("EUR" in g for g in gaps)
    assert any("OPTION" in g for g in gaps)
    ro = CAPABILITY_MATRIX["snaptrade:interactive-brokers"].supports(_plain_sheet(), "ETF")
    assert "READ-only" in ro[0] and any("unsafe to retry" in g for g in ro)
    for name, caps in CAPABILITY_MATRIX.items():
        if name != "foldmark-paper":
            assert caps.connection_scope == "READ" and not caps.production_approved, name


def _plain_sheet() -> OrderSheet:
    return OrderSheet(
        tenant=TENANT,
        account=ACCOUNT,
        mode=TenantMode.PRACTICE,
        instrument_id="ins-001",
        side="BUY",
        quantity=Decimal("1"),
        order_type=OrderType.MARKET,
        limit_price=None,
        time_in_force=TimeInForce.DAY,
        currency="CAD",
        expires_at=T0 + timedelta(hours=1),
        model_id="manual:user-entered-v1",
        model_version="1",
        policy_version="routing-risk-v1",
        data_snapshot="s",
        account_snapshot_version=1,
        proposal_id="p",
        reference_price=Decimal("100"),
    )


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
        elif isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
    return out


def test_shadow_module_cannot_reach_a_broker() -> None:
    imports = _imports(SRC / "shadow.py")
    assert not {i for i in imports if i.endswith(("broker", "orders", "drill"))}, imports
    from axiom.routing.shadow import ShadowRunner

    assert not [m for m in dir(ShadowRunner) if "submit" in m or "broker" in m]


def test_risk_module_is_independent_of_proposal_and_chat_code() -> None:
    imports = _imports(SRC / "risk.py")
    banned = (
        "axiom.execution",
        "axiom.api",
        "axiom.agents",
        "axiom.forecasting",
        "axiom.routing.orders",
    )
    assert not [i for i in imports if i.startswith(banned)], imports


def test_live_ready_rig_is_live_shaped_only(tmp_path: Path) -> None:
    r = live_ready_rig(tmp_path)
    assert r.broker.capabilities.broker == "contract-double-live-shape"
    assert r.deployment.environment == "drill"
