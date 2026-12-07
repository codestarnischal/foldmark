"""The SYNTHETIC fixture (tests/fixtures/synthetic_market_v1) as canonical events.

The fixture is close-only, so each bar's open, high and low equal its close. Every event carries
origin SYNTHETIC and feed mode SYNTHETIC; nothing here is market data.
"""

from __future__ import annotations

import csv
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from axiom.dataplane.events import (
    Bar,
    Event,
    FeedMode,
    FxRate,
    InstrumentDef,
    Origin,
    Payload,
    SessionDef,
    UniverseMembership,
)

SOURCE = "fixture:synthetic_market_v1"
UNIVERSE = "fixture-universe"


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as fh:
        return list(csv.DictReader(fh))


def events(fixture_dir: Path) -> list[Event]:
    out: list[Event] = []
    cal = _rows(fixture_dir / "calendar.csv")
    first_open = datetime.fromisoformat(cal[0]["open_utc"])

    def ev(
        key: str,
        entity: str,
        venue: str,
        ccy: str | None,
        observed: datetime,
        available: datetime,
        payload: Payload,
    ) -> Event:
        return Event(
            key,
            1,
            entity,
            venue,
            ccy,
            observed,
            available,
            available,
            SOURCE,
            "v1",
            Origin.SYNTHETIC,
            FeedMode.SYNTHETIC,
            payload,
        )

    mics: dict[str, str] = {}
    for r in _rows(fixture_dir / "instruments.csv"):
        mics[r["instrument_id"]] = r["mic"]
        d = InstrumentDef(
            r["instrument_id"],
            r["symbol"],
            r["mic"],
            r["asset_class"],
            r["currency"],
            r["name"],
            Decimal(r["tick"]),
            fractional=r["fractional"] == "true",
        )
        out.append(
            ev(
                f"instrument:{d.instrument_id}",
                d.instrument_id,
                d.mic,
                d.currency,
                first_open,
                first_open,
                d,
            )
        )
        out.append(
            ev(
                f"universe:{UNIVERSE}:{d.instrument_id}",
                d.instrument_id,
                d.mic,
                None,
                first_open,
                first_open,
                UniverseMembership(UNIVERSE, d.instrument_id, date.fromisoformat(cal[0]["date"])),
            )
        )
    for c in cal:
        for mic in sorted(set(mics.values())):
            s = SessionDef(
                mic,
                date.fromisoformat(c["date"]),
                datetime.fromisoformat(c["open_utc"]),
                datetime.fromisoformat(c["close_utc"]),
                "REGULAR",
            )
            out.append(ev(f"session:{mic}:{c['date']}", mic, mic, None, first_open, first_open, s))
    ccy = {r["instrument_id"]: r["currency"] for r in _rows(fixture_dir / "instruments.csv")}
    for r in _rows(fixture_dir / "bars.csv"):
        px = Decimal(r["close"])
        b = Bar(
            r["instrument_id"],
            date.fromisoformat(r["date"]),
            "1d",
            px,
            px,
            px,
            px,
            int(r["volume"]),
        )
        out.append(
            ev(
                f"bar:{r['instrument_id']}:{r['date']}:1d",
                r["instrument_id"],
                mics[r["instrument_id"]],
                ccy[r["instrument_id"]],
                datetime.fromisoformat(r["observed_at_utc"]),
                datetime.fromisoformat(r["available_at_utc"]),
                b,
            )
        )
    for r in _rows(fixture_dir / "fx.csv"):
        fx = FxRate(r["base"], r["quote"], Decimal(r["rate"]), "fixture fixing")
        out.append(
            ev(
                f"fx:fixture:{r['base']}{r['quote']}:{r['date']}",
                f"{r['base']}/{r['quote']}",
                "FIXTURE",
                r["quote"],
                datetime.fromisoformat(r["observed_at_utc"]),
                datetime.fromisoformat(r["available_at_utc"]),
                fx,
            )
        )
    return out
