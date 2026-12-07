"""The sourced cost map (axiom.infra.costs).

The scanner is checked on a small offer file written in AWS's layout; the estimate is checked
against the committed price snapshot and recomputed by hand for the larger lines. No network.
"""

from __future__ import annotations

import json
import re
import shutil
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from axiom.cli import main
from axiom.infra import costs
from axiom.infra.hcl import UNKNOWN
from axiom.paths import repo_root

TF = repo_root() / "infra" / "terraform"
SNAPSHOT = repo_root() / "infra" / "pricing" / "prices.json"

OFFER = """{
  "formatVersion" : "v1.0",
  "disclaimer" : "This pricing list is for informational purposes only.",
  "offerCode" : "AmazonEC2",
  "version" : "20260101000000",
  "publicationDate" : "2026-01-01T00:00:00Z",
  "products" : {
    "AAA" : {
      "sku" : "AAA",
      "productFamily" : "NAT Gateway",
      "attributes" : {
        "location" : "Canada (Central)",
        "usagetype" : "CAN1-NatGateway-Hours",
        "operation" : "NatGateway"
      }
    },
    "BBB" : {
      "sku" : "BBB",
      "productFamily" : "Storage",
      "attributes" : {
        "usagetype" : "CAN1-TimedStorage-ByteHrs",
        "storageClass" : "General Purpose",
        "note" : "a \\"quoted\\" value"
      }
    },
    "CCC" : {
      "sku" : "CCC",
      "productFamily" : "Storage",
      "attributes" : {
        "usagetype" : "CAN1-TimedStorage-ByteHrs",
        "storageClass" : "Archive"
      }
    }
  },
  "terms" : {
    "OnDemand" : {
      "AAA" : {
        "AAA.JRTCKXETXF" : {
          "offerTermCode" : "JRTCKXETXF",
          "sku" : "AAA",
          "priceDimensions" : {
            "AAA.JRTCKXETXF.6YS6EN2CT7" : {
              "rateCode" : "AAA.JRTCKXETXF.6YS6EN2CT7",
              "description" : "$0.05 per NAT Gateway Hour",
              "beginRange" : "0",
              "endRange" : "Inf",
              "unit" : "Hrs",
              "pricePerUnit" : {
                "USD" : "0.0500000000"
              },
              "appliesTo" : [ ]
            }
          },
          "termAttributes" : { }
        }
      },
      "BBB" : {
        "BBB.JRTCKXETXF" : {
          "offerTermCode" : "JRTCKXETXF",
          "sku" : "BBB",
          "priceDimensions" : {
            "BBB.JRTCKXETXF.PGHJ3S3EYE" : {
              "rateCode" : "BBB.JRTCKXETXF.PGHJ3S3EYE",
              "description" : "next 450 TB",
              "beginRange" : "51200",
              "endRange" : "512000",
              "unit" : "GB-Mo",
              "pricePerUnit" : {
                "USD" : "0.0240000000"
              },
              "appliesTo" : [ ]
            },
            "BBB.JRTCKXETXF.D42MF2PVJS" : {
              "rateCode" : "BBB.JRTCKXETXF.D42MF2PVJS",
              "description" : "first 50 TB",
              "beginRange" : "0",
              "endRange" : "51200",
              "unit" : "GB-Mo",
              "pricePerUnit" : {
                "USD" : "0.0250000000"
              },
              "appliesTo" : [ ]
            },
            "BBB.JRTCKXETXF.PXJDJ3YRG3" : {
              "rateCode" : "BBB.JRTCKXETXF.PXJDJ3YRG3",
              "description" : "over 500 TB",
              "beginRange" : "512000",
              "endRange" : "Inf",
              "unit" : "GB-Mo",
              "pricePerUnit" : {
                "USD" : "0.0230000000"
              },
              "appliesTo" : [ ]
            }
          },
          "termAttributes" : { }
        }
      }
    },
    "Reserved" : {
      "AAA" : {
        "AAA.RESERVED" : {
          "sku" : "AAA",
          "priceDimensions" : {
            "AAA.RESERVED.X" : {
              "rateCode" : "AAA.RESERVED.X",
              "beginRange" : "0",
              "endRange" : "Inf",
              "unit" : "Hrs",
              "pricePerUnit" : {
                "USD" : "0.0010000000"
              }
            }
          }
        }
      }
    }
  }
}
"""

NAT = costs._spec("nat", "AmazonEC2", "ca-central-1", usagetype="CAN1-NatGateway-Hours")
GP = costs._spec(
    "gp",
    "AmazonEC2",
    "ca-central-1",
    usagetype="CAN1-TimedStorage-ByteHrs",
    storageClass="General Purpose",
)


def _scan(specs: list[costs.PriceSpec], text: str = OFFER) -> costs.OfferScan:
    return costs.scan_offer(text.splitlines(), specs)


def test_scan_reads_the_header_matches_products_and_stops_before_reserved_terms() -> None:
    scan = _scan([NAT, GP])
    assert scan.header == {
        "offerCode": "AmazonEC2",
        "version": "20260101000000",
        "publicationDate": "2026-01-01T00:00:00Z",
    }
    assert scan.matches == {"nat": ["AAA"], "gp": ["BBB"]}
    assert set(scan.products) == {"AAA", "BBB"}  # CCC matched nothing and is not kept
    assert scan.products["BBB"]["note"] == 'a \\"quoted\\" value'
    nat = costs._record(NAT, scan)
    assert nat["tiers"] == [
        {
            "from": "0",
            "to": "Inf",
            "usd": "0.0500000000",
            "description": "$0.05 per NAT Gateway Hour",
        }
    ]  # the reserved 0.001 rate is never read
    gp = costs._record(GP, scan)
    assert [t["from"] for t in gp["tiers"]] == ["0", "51200", "512000"]  # sorted by range
    assert gp["unit"] == "GB-Mo"


def test_the_scan_agrees_with_a_full_json_parse() -> None:
    full = json.loads(OFFER)
    scan = _scan([GP])
    rec = costs._record(GP, scan)
    dims = next(iter(full["terms"]["OnDemand"]["BBB"].values()))["priceDimensions"].values()
    assert sorted(t["usd"] for t in rec["tiers"]) == sorted(d["pricePerUnit"]["USD"] for d in dims)


def test_a_spec_must_match_exactly_one_sku_with_one_on_demand_term() -> None:
    loose = costs._spec("loose", "AmazonEC2", "ca-central-1", usagetype="CAN1-TimedStorage-ByteHrs")
    with pytest.raises(costs.PriceError, match="2 SKUs"):
        costs._record(loose, _scan([loose]))
    absent = costs._spec("absent", "AmazonEC2", "ca-central-1", usagetype="CAN1-Nothing")
    with pytest.raises(costs.PriceError, match="0 SKUs"):
        costs._record(absent, _scan([absent]))
    twice = OFFER.replace(
        '"AAA.JRTCKXETXF" : {',
        '"AAA.OTHERTERM" : {\n"sku" : "AAA",\n"rateCode" : "AAA.OTHERTERM.X",\n'
        '"beginRange" : "0",\n"USD" : "0.9"\n},\n"AAA.JRTCKXETXF" : {',
    )
    with pytest.raises(costs.PriceError, match="more than one on-demand term"):
        costs._record(NAT, _scan([NAT], twice))


def test_tiered_cost_spans_the_tiers() -> None:
    snapshot = {"prices": {k.key: _flat("1") for k in costs.PRICE_SPECS}}
    snapshot["prices"]["s3_standard_gb_month"] = costs._record(GP, _scan([GP]))
    prices = costs.Prices(snapshot)
    assert prices.cost("s3_standard_gb_month", Decimal(100)) == Decimal("2.5")
    over = prices.cost("s3_standard_gb_month", Decimal(51300))
    assert over == Decimal(51200) * Decimal("0.025") + Decimal(100) * Decimal("0.024")


def _flat(usd: str) -> dict[str, Any]:
    return {"tiers": [{"from": "0", "to": "Inf", "usd": usd, "description": ""}]}


def test_a_snapshot_missing_a_price_is_refused() -> None:
    with pytest.raises(costs.PriceError, match="axiom infra prices"):
        costs.Prices({"prices": {}})


def test_refresh_writes_a_sourced_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(costs, "PRICE_SPECS", (NAT, GP))
    versioned = "/offers/v1.0/aws/AmazonEC2/20260101000000/ca-central-1/index.json"

    class Resp:
        def __init__(self, body: str, status: int = 200) -> None:
            self.body, self.status_code = body, status

        @property
        def ok(self) -> bool:
            return self.status_code == 200

        def json(self) -> Any:
            return json.loads(self.body)

        def raise_for_status(self) -> None:
            assert self.ok

        def iter_lines(self) -> list[bytes]:
            return [line.encode() for line in self.body.splitlines()]

        def __enter__(self) -> Resp:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

    class Session:
        def __init__(self) -> None:
            self.urls: list[str] = []

        def get(self, url: str, **kw: Any) -> Resp:
            self.urls.append(url)
            if url.endswith("region_index.json"):
                index = {"regions": {"ca-central-1": {"currentVersionUrl": versioned}}}
                return Resp(json.dumps(index))
            assert url == costs.PRICE_HOST + versioned and kw.get("stream") is True
            return Resp(OFFER)

    out, session = tmp_path / "prices.json", Session()
    snapshot = costs.refresh(out, session)
    assert json.loads(out.read_text()) == snapshot
    assert snapshot["offers"] == {
        "AmazonEC2/ca-central-1": {
            "url": costs.PRICE_HOST + versioned,
            "version": "20260101000000",
            "publicationDate": "2026-01-01T00:00:00Z",
        }
    }
    assert snapshot["prices"]["nat"]["sku"] == "AAA"
    assert len(session.urls) == 2  # one index, one offer for both specs


# --- the committed snapshot and the estimate ---------------------------------------------------


@pytest.fixture(scope="module")
def prices() -> costs.Prices:
    return costs.Prices.load(SNAPSHOT)


def test_the_committed_snapshot_is_sourced_and_complete(prices: costs.Prices) -> None:
    snap = prices.snapshot
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", snap["retrieved"])
    assert {s.key for s in costs.PRICE_SPECS} == set(snap["prices"])
    for spec in costs.PRICE_SPECS:
        rec = snap["prices"][spec.key]
        offer = snap["offers"][f"{spec.offer}/{spec.region}"]
        assert offer["url"] == (
            f"{costs.PRICE_HOST}/offers/v1.0/aws/{spec.offer}/{offer['version']}/{spec.region}"
            "/index.json"
        ), spec.key
        assert re.fullmatch(r"[A-Z0-9]{16}", rec["sku"]), spec.key
        assert all(Decimal(t["usd"]) > 0 for t in rec["tiers"]), spec.key


def test_inputs_overlay_tfvars_on_stack_defaults() -> None:
    v = costs.environment_inputs(TF, "production")
    assert v["db_instance_class"] == "db.t4g.small"  # tfvars
    assert v["app_cpu"] == 512  # stack default
    assert v["app_secrets"] == {}
    assert costs.value('{\n  A = "x"\n  "B" = 2\n}') == {"A": "x", "B": 2}
    assert costs.value("{ a = { b = 1 } }") == {"a": UNKNOWN}  # one level only


def test_key_and_alarm_counts_come_from_the_terraform() -> None:
    # keys module: 6 symmetric purposes + ML-DSA; ci: image signing; bootstrap: state
    assert costs.kms_key_count(TF, enable_release=True) == 9
    assert costs.kms_key_count(TF, enable_release=False) == 8
    assert costs.alarm_count(TF, database=False) == 4
    assert costs.alarm_count(TF, database=True) == 6


def _line(est: costs.Estimate, component: str) -> costs.Line:
    return next(ln for ln in est.lines if ln.component == component)


def test_staging_estimate_by_hand(prices: costs.Prices) -> None:
    est = costs.estimate(TF, "staging", prices)
    p, h = prices.unit, Decimal(730)
    fargate = h * (Decimal("0.5") * p("fargate_vcpu_hour") + 1 * p("fargate_gb_hour"))
    assert _line(est, "Fargate: app tasks").usd == fargate
    assert _line(est, "NAT gateways").usd == h * p("nat_hour")
    assert _line(est, "Load balancer (internal ALB)").usd == h * p("alb_hour")
    assert _line(est, "KMS keys").usd == 9 * p("kms_key_month")
    names = {ln.component for ln in est.lines}
    assert not names & {
        "WAF web ACL and rules",
        "RDS PostgreSQL instance",
        "VPC flow logs (REJECT)",
    }
    assert est.running == sum((ln.usd for ln in est.lines), Decimal(0)).quantize(Decimal("0.01"))
    assert Decimal(0) < est.idle < est.running <= est.budget_usd == 150


def test_production_estimate_prices_the_database_waf_and_second_nat(prices: costs.Prices) -> None:
    est = costs.estimate(TF, "production", prices)
    p, h = prices.unit, Decimal(730)
    assert _line(est, "RDS PostgreSQL instance").usd == h * p("rds_db_t4g_small_multi_az")
    assert _line(est, "RDS gp3 storage").usd == 20 * p("rds_gp3_multi_az_gb_month")
    assert _line(est, "NAT gateways").usd == 2 * h * p("nat_hour")
    waf = _line(est, "WAF web ACL and rules")
    assert waf.usd == p("waf_acl_month") + 3 * p("waf_rule_month") and waf.idle
    assert _line(est, "KMS keys").usd == 8 * p("kms_key_month")
    assert est.running <= est.budget_usd == 400
    staging = costs.estimate(TF, "staging", prices)
    assert est.idle > staging.idle  # a database, a second NAT gateway and the WAF never sleep


def test_every_line_names_prices_in_the_snapshot(prices: costs.Prices) -> None:
    for env in ("staging", "production"):
        for ln in costs.estimate(TF, env, prices).lines:
            assert ln.prices and set(ln.prices) <= set(prices.prices), ln.component
            assert ln.usd > 0, ln.component


def test_cli_cost_writes_json_and_fails_over_budget(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "cost.json"
    assert main(["infra", "cost", "--env", "staging", "--json", str(out)]) == 0
    data = json.loads(out.read_text())
    assert data["environment"] == "staging" and data["budget"] == "150"
    assert Decimal(data["monthly_idle_floor"]) < Decimal(data["monthly_running"])
    assert "idle floor" in capsys.readouterr().out

    root = tmp_path / "terraform"
    shutil.copytree(TF, root)
    tfvars = root / "envs" / "staging" / "terraform.tfvars"
    tfvars.write_text(
        tfvars.read_text().replace("monthly_budget_usd = 150", "monthly_budget_usd = 50")
    )
    assert main(["infra", "cost", "--env", "staging", "--root", str(root)]) == 1
    assert main(["infra", "cost", "--env", "staging", "--prices", str(tmp_path / "none")]) == 1
