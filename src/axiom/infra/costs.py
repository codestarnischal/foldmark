"""Monthly AWS cost estimate for infra/terraform, from a committed and sourced price snapshot.

Prices come from the public AWS Price List bulk files (pricing.us-east-1.amazonaws.com; no AWS
account or key is involved). ``axiom infra prices`` downloads the offers this stack uses, keeps
only the SKUs listed in PRICE_SPECS and writes them, with each offer's version and URL, to
infra/pricing/prices.json. ``axiom infra cost`` works offline from that file and the
environment's terraform.tfvars.

Usage figures (traffic, log volume, storage) are the written-out assumptions in ``Usage`` for a
small pilot, not measurements. Amounts are AWS list prices in USD before tax, credits, free
tiers and discounts. This is an estimate for planning and for setting the budget alarm, not a
quote or a bill.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from axiom.infra.hcl import Block, literal, parse, split_top

PRICE_HOST = "https://pricing.us-east-1.amazonaws.com"
HOURS_PER_MONTH = Decimal(730)  # the hours-per-month convention AWS price pages use
DB_CLASSES = ("db.t4g.micro", "db.t4g.small", "db.t4g.medium", "db.m7g.large")
CENT = Decimal("0.01")


class PriceError(RuntimeError):
    pass


@dataclass(frozen=True)
class PriceSpec:
    key: str
    offer: str
    region: str  # offer file: a Region code, or aws-other for global services
    match: tuple[tuple[str, str], ...]  # product attributes (or productFamily) that must match


def _spec(key: str, offer: str, region: str, **match: str) -> PriceSpec:
    return PriceSpec(key, offer, region, tuple(sorted(match.items())))


CA = "ca-central-1"
PRICE_SPECS: tuple[PriceSpec, ...] = (
    _spec("fargate_vcpu_hour", "AmazonECS", CA, usagetype="CAN1-Fargate-vCPU-Hours:perCPU"),
    _spec("fargate_gb_hour", "AmazonECS", CA, usagetype="CAN1-Fargate-GB-Hours"),
    _spec(
        "alb_hour",
        "AWSELB",
        CA,
        usagetype="CAN1-LoadBalancerUsage",
        productFamily="Load Balancer-Application",
    ),
    _spec(
        "alb_lcu_hour",
        "AWSELB",
        CA,
        usagetype="CAN1-LCUUsage",
        productFamily="Load Balancer-Application",
    ),
    _spec("nat_hour", "AmazonEC2", CA, usagetype="CAN1-NatGateway-Hours"),
    _spec("nat_gb", "AmazonEC2", CA, usagetype="CAN1-NatGateway-Bytes"),
    _spec("public_ipv4_hour", "AmazonVPC", CA, usagetype="CAN1-PublicIPv4:InUseAddress"),
    *(
        _spec(
            f"rds_{cls.replace('.', '_')}_{az}",
            "AmazonRDS",
            CA,
            productFamily="Database Instance",
            databaseEngine="PostgreSQL",
            instanceType=cls,
            usagetype=f"CAN1-{'Multi-AZUsage' if az == 'multi_az' else 'InstanceUsage'}:{cls}",
        )
        for cls in DB_CLASSES
        for az in ("single_az", "multi_az")
    ),
    _spec(
        "rds_gp3_single_az_gb_month",
        "AmazonRDS",
        CA,
        usagetype="CAN1-RDS:GP3-Storage",
        databaseEngine="PostgreSQL",
    ),
    _spec(
        "rds_gp3_multi_az_gb_month",
        "AmazonRDS",
        CA,
        usagetype="CAN1-RDS:Multi-AZ-GP3-Storage",
        databaseEngine="PostgreSQL",
    ),
    _spec(
        "rds_backup_gb_month",
        "AmazonRDS",
        CA,
        usagetype="CAN1-RDS:ChargedBackupUsage",
        databaseEngine="PostgreSQL",
    ),
    _spec(
        "cloudfront_gb_canada",
        "AmazonCloudFront",
        "aws-other",
        usagetype="CA-DataTransfer-Out-Bytes",
    ),
    _spec(
        "cloudfront_gb_us", "AmazonCloudFront", "aws-other", usagetype="US-DataTransfer-Out-Bytes"
    ),
    _spec(
        "cloudfront_request_canada",
        "AmazonCloudFront",
        "aws-other",
        usagetype="CA-Requests-Tier2-HTTPS",
    ),
    _spec(
        "cloudfront_request_us",
        "AmazonCloudFront",
        "aws-other",
        usagetype="US-Requests-Tier2-HTTPS",
    ),
    _spec("logs_ingest_gb", "AmazonCloudWatch", CA, usagetype="CAN1-DataProcessing-Bytes"),
    _spec("logs_storage_gb_month", "AmazonCloudWatch", CA, usagetype="CAN1-TimedStorage-ByteHrs"),
    _spec("vended_logs_gb", "AmazonCloudWatch", CA, usagetype="CAN1-VendedLog-Bytes"),
    _spec("alarm_month", "AmazonCloudWatch", CA, usagetype="CAN1-CW:AlarmMonitorUsage"),
    _spec("metric_month", "AmazonCloudWatch", CA, usagetype="CAN1-CW:MetricMonitorUsage"),
    _spec(
        "s3_standard_gb_month",
        "AmazonS3",
        CA,
        usagetype="CAN1-TimedStorage-ByteHrs",
        storageClass="General Purpose",
    ),
    _spec("s3_put_request", "AmazonS3", CA, usagetype="CAN1-Requests-Tier1"),
    _spec("s3_get_request", "AmazonS3", CA, usagetype="CAN1-Requests-Tier2"),
    _spec("kms_key_month", "awskms", CA, usagetype="ca-central-1-KMS-Keys"),
    _spec("kms_request", "awskms", CA, usagetype="ca-central-1-KMS-Requests"),
    _spec("kms_asymmetric_request", "awskms", CA, usagetype="ca-central-1-KMS-Requests-Asymmetric"),
    _spec("ecr_gb_month", "AmazonECR", CA, usagetype="CAN1-TimedStorage-ByteHrs"),
    _spec("secret_month", "AWSSecretsManager", CA, usagetype="CAN1-AWSSecretsManager-Secrets"),
    _spec("cloudtrail_data_event", "AWSCloudTrail", CA, usagetype="CAN1-DataEventsRecorded"),
    _spec("waf_acl_month", "awswaf", "aws-other", usagetype="Global-WebACLV2"),
    _spec("waf_rule_month", "awswaf", "aws-other", usagetype="Global-RuleV2"),
    _spec("waf_request", "awswaf", "aws-other", usagetype="Global-RequestV2-Tier0"),
    _spec("route53_zone_month", "AmazonRoute53", "aws-other", usagetype="HostedZone"),
)

# --- refreshing the snapshot (network) --------------------------------------------------------

_PAIR = re.compile(r'^\s*"([^"]+)"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,?\s*$')
_OPEN = re.compile(r'^\s*"([^"]+)"\s*:\s*\{\s*$')


@dataclass
class OfferScan:
    header: dict[str, str] = field(default_factory=dict)
    products: dict[str, dict[str, str]] = field(default_factory=dict)  # matched SKUs only
    matches: dict[str, list[str]] = field(default_factory=dict)  # spec key -> SKUs
    dims: dict[str, list[dict[str, str]]] = field(default_factory=dict)  # SKU -> on-demand rates


def scan_offer(lines: Iterable[str], specs: Iterable[PriceSpec]) -> OfferScan:
    """One pass over an offer file: AWS publishes it as indented JSON, products before terms.
    Streaming keeps the 300 MB EC2 offer out of memory; only matching SKUs are kept."""
    wanted = list(specs)
    out = OfferScan()
    section, sku = "header", ""
    product: dict[str, str] = {}
    dim: dict[str, str] | None = None

    def close(product: dict[str, str]) -> None:
        for spec in wanted:
            if product and all(product.get(k) == v for k, v in spec.match):
                out.matches.setdefault(spec.key, []).append(product["sku"])
                out.products[product["sku"]] = product

    for line in lines:
        opened = _OPEN.match(line)
        pair = _PAIR.match(line)
        if section == "header":
            if pair and pair.group(1) in ("offerCode", "version", "publicationDate"):
                out.header[pair.group(1)] = pair.group(2)
            if opened and opened.group(1) == "products":
                section = "products"
        elif section == "products":
            if opened and opened.group(1) == "terms":
                close(product)
                section = "terms"
            elif pair and pair.group(1) == "sku":
                close(product)
                product = {"sku": pair.group(2)}
            elif pair:
                product[pair.group(1)] = pair.group(2)
        elif section == "terms":
            if opened and opened.group(1) == "OnDemand":
                section = "ondemand"
        elif section == "ondemand":
            if opened and opened.group(1) == "Reserved":
                break
            if not pair:
                continue
            key, value = pair.groups()
            if key == "sku":
                sku, dim = value, None
            elif sku in out.products and key == "rateCode":
                dim = {"rateCode": value}
                out.dims.setdefault(sku, []).append(dim)
            elif dim is not None and key in (
                "description",
                "beginRange",
                "endRange",
                "unit",
                "USD",
            ):
                dim[key] = value
    return out


def _record(spec: PriceSpec, scan: OfferScan) -> dict[str, Any]:
    skus = scan.matches.get(spec.key, [])
    if len(skus) != 1:
        raise PriceError(
            f"{spec.key}: {len(skus)} SKUs in {spec.offer}/{spec.region} match {spec.match}"
        )
    sku = skus[0]
    dims = sorted(scan.dims.get(sku, []), key=lambda d: Decimal(d.get("beginRange", "0")))
    if not dims or any("USD" not in d for d in dims):
        raise PriceError(f"{spec.key}: no on-demand USD price for SKU {sku}")
    if len({d.get("beginRange", "0") for d in dims}) != len(dims):
        raise PriceError(f"{spec.key}: SKU {sku} has more than one on-demand term")
    product = scan.products[sku]
    return {
        "offer": spec.offer,
        "region": spec.region,
        "sku": sku,
        "usagetype": product.get("usagetype", ""),
        "unit": dims[0].get("unit", ""),
        "tiers": [
            {
                "from": d.get("beginRange", "0"),
                "to": d.get("endRange", "Inf"),
                "usd": d["USD"],
                "description": d.get("description", ""),
            }
            for d in dims
        ],
    }


def refresh(out: Path, session: Any = None) -> dict[str, Any]:
    """Download the offers PRICE_SPECS name and write the snapshot. Needs the network."""
    import requests

    sess = session or requests.Session()
    groups: dict[tuple[str, str], list[PriceSpec]] = {}
    for spec in PRICE_SPECS:
        groups.setdefault((spec.offer, spec.region), []).append(spec)
    offers: dict[str, dict[str, str]] = {}
    prices: dict[str, Any] = {}
    for (offer, region), specs in sorted(groups.items()):
        url = f"{PRICE_HOST}/offers/v1.0/aws/{offer}/current/{region}/index.json"
        index = sess.get(
            f"{PRICE_HOST}/offers/v1.0/aws/{offer}/current/region_index.json", timeout=60
        )
        if index.ok and region in index.json().get("regions", {}):
            url = PRICE_HOST + index.json()["regions"][region]["currentVersionUrl"]
        with sess.get(url, timeout=300, stream=True) as resp:
            resp.raise_for_status()
            scan = scan_offer((line.decode() for line in resp.iter_lines()), specs)
        offers[f"{offer}/{region}"] = {
            "url": url,
            "version": scan.header.get("version", ""),
            "publicationDate": scan.header.get("publicationDate", ""),
        }
        for spec in specs:
            prices[spec.key] = _record(spec, scan)
    snapshot = {
        "retrieved": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": f"{PRICE_HOST} (AWS Price List bulk API, public offer files)",
        "currency": "USD",
        "note": "On-demand list prices. AWS: prices are subject to the terms on aws.amazon.com.",
        "offers": offers,
        "prices": dict(sorted(prices.items())),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(snapshot, indent=2, sort_keys=False) + "\n")
    return snapshot


# --- estimating (offline) ---------------------------------------------------------------------


class Prices:
    def __init__(self, snapshot: dict[str, Any]) -> None:
        self.snapshot = snapshot
        self.prices: dict[str, Any] = snapshot["prices"]
        missing = {s.key for s in PRICE_SPECS} - set(self.prices)
        if missing:
            raise PriceError(f"snapshot lacks {sorted(missing)}: run `axiom infra prices`")

    @classmethod
    def load(cls, path: Path) -> Prices:
        return cls(json.loads(path.read_text()))

    def unit(self, key: str) -> Decimal:
        return Decimal(self.prices[key]["tiers"][0]["usd"])

    def cost(self, key: str, quantity: Decimal) -> Decimal:
        """Tiered cost of a monthly quantity (tiers are in the price's own unit)."""
        total, left = Decimal(0), quantity
        for tier in self.prices[key]["tiers"]:
            lo = Decimal(tier["from"])
            hi = None if tier["to"] == "Inf" else Decimal(tier["to"])
            if left <= 0:
                break
            span = left if hi is None else min(left, hi - lo)
            total += span * Decimal(tier["usd"])
            left -= span
        return total


@dataclass(frozen=True)
class Usage:
    """Assumed monthly usage of a small pilot (tens of users). Not measured."""

    nat_gb: Decimal = Decimal(15)  # image pulls on deploys, AWS API calls, data-provider fetches
    alb_lcu: Decimal = Decimal("0.1")  # average LCUs while serving light traffic
    cloudfront_gb: Decimal = Decimal(30)  # web bundle and API responses to viewers
    cloudfront_requests: Decimal = Decimal(1_500_000)
    canada_share: Decimal = Decimal("0.7")  # the rest served from US edges
    app_log_gb: Decimal = Decimal(2)  # redacted JSON access and app logs
    flow_log_gb: Decimal = Decimal(1)  # REJECT-only flow logs (production)
    s3_gb: Decimal = Decimal(20)  # access logs, trail, backups, research files
    s3_puts: Decimal = Decimal(200_000)
    s3_gets: Decimal = Decimal(1_000_000)
    kms_requests: Decimal = Decimal(200_000)  # S3 bucket keys keep this low
    kms_asymmetric_requests: Decimal = Decimal(10_000)  # checkpoint and image signatures
    ecr_gb: Decimal = Decimal(10)  # retained images share most layers
    insights_metrics: Decimal = Decimal(30)  # Container Insights metrics when enabled
    insights_log_gb: Decimal = Decimal(1)  # Container Insights performance log events
    research_hours_per_run: Decimal = Decimal("0.25")
    research_runs: Decimal = Decimal(22)  # weekday runs in a month
    trail_data_events: Decimal = Decimal(50_000)  # writes to the audit bucket
    db_extra_backup_gb: Decimal = Decimal(0)  # backups up to the database size are included

    def describe(self) -> dict[str, str]:
        return {k: str(v) for k, v in asdict(self).items()}


@dataclass(frozen=True)
class Line:
    component: str
    detail: str
    usd: Decimal
    prices: tuple[str, ...]
    idle: bool  # billed even when no task runs (image_digest empty)


@dataclass
class Estimate:
    environment: str
    lines: list[Line]
    budget_usd: Decimal
    inputs: dict[str, Any]
    usage: dict[str, str]
    snapshot: dict[str, Any]

    @property
    def running(self) -> Decimal:
        return sum((ln.usd for ln in self.lines), Decimal(0)).quantize(CENT, ROUND_HALF_UP)

    @property
    def idle(self) -> Decimal:
        return sum((ln.usd for ln in self.lines if ln.idle), Decimal(0)).quantize(
            CENT, ROUND_HALF_UP
        )

    def as_json(self) -> str:
        return json.dumps(
            {
                "environment": self.environment,
                "currency": "USD",
                "monthly_running": str(self.running),
                "monthly_idle_floor": str(self.idle),
                "budget": str(self.budget_usd),
                "lines": [
                    {**asdict(ln), "usd": str(ln.usd.quantize(CENT, ROUND_HALF_UP))}
                    for ln in self.lines
                ],
                "inputs": self.inputs,
                "usage_assumptions": self.usage,
                "price_snapshot": {
                    "retrieved": self.snapshot.get("retrieved"),
                    "offers": self.snapshot.get("offers"),
                },
            },
            indent=2,
            default=str,
        )


def value(expr: str) -> Any:
    """``literal`` plus one level of map: {k = v} as a dict of literals (UNKNOWN otherwise)."""
    e = expr.strip()
    if not (e.startswith("{") and e.endswith("}")):
        return literal(e)
    out: dict[str, Any] = {}
    for line in split_top(e[1:-1], "\n"):
        for item in split_top(line, ","):
            key, sep, rest = item.partition("=")
            if not sep or rest.startswith(("=", ">")):
                return literal(e)
            out[key.strip().strip('"')] = literal(rest)
    return out


def environment_inputs(root: Path, env: str) -> dict[str, Any]:
    """Stack variable defaults overlaid with envs/<env>/terraform.tfvars (literal values)."""
    variables: dict[str, Any] = {}
    for f in sorted((root / "stack").glob("*.tf")):
        for b in parse(f.read_text(), str(f)).blocks:
            if b.type == "variable" and "default" in b.attrs:
                variables[b.labels[0]] = value(b.attrs["default"])
    tfvars = root / "envs" / env / "terraform.tfvars"
    for key, expr in parse(tfvars.read_text(), str(tfvars)).attrs.items():
        variables[key] = value(expr)
    return variables


def _blocks(root: Path, module: str) -> list[Block]:
    blocks: list[Block] = []
    for f in sorted((root / "modules" / module).glob("*.tf")):
        blocks += parse(f.read_text(), str(f)).blocks
    return blocks


def kms_key_count(root: Path, enable_release: bool) -> int:
    """Keys one environment's account holds: those of the keys module (a for_each over a local
    map counts its entries), the release signing key when releases are built there (ci module,
    count on enable_release) and the Terraform state key the bootstrap creates."""
    blocks = _blocks(root, "keys")
    local_maps = {
        name: value(expr) for b in blocks if b.type == "locals" for name, expr in b.attrs.items()
    }
    total = 0
    for b in blocks:
        if b.type != "resource" or b.labels[0] != "aws_kms_key":
            continue
        each = b.attrs.get("for_each", "").strip()
        if not each:
            total += 1
            continue
        mapping = local_maps.get(each.removeprefix("local."))
        if not isinstance(mapping, dict):
            raise PriceError(f"cannot count {b.address}: for_each = {each}")
        total += len(mapping)
    return total + (1 if enable_release else 0) + 1


def alarm_count(root: Path, database: bool) -> int:
    """Metric alarms in the operations module; the counted ones exist only with a database."""
    alarms = [
        b
        for b in _blocks(root, "operations")
        if b.type == "resource" and b.labels[0] == "aws_cloudwatch_metric_alarm"
    ]
    return sum(1 for b in alarms if "count" not in b.attrs or database)


def _num(value: Any, default: int | str) -> Decimal:
    return Decimal(str(value if isinstance(value, int | float) else default))


def estimate(root: Path, env: str, prices: Prices, usage: Usage | None = None) -> Estimate:
    u = usage or Usage()
    v = environment_inputs(root, env)
    h = HOURS_PER_MONTH
    lines: list[Line] = []

    def add(component: str, detail: str, usd: Decimal, keys: tuple[str, ...], idle: bool) -> None:
        lines.append(Line(component, detail, usd, keys, idle))

    p = prices
    # compute
    tasks = _num(v.get("app_desired_count"), 1)
    vcpu, mem = _num(v.get("app_cpu"), 256) / 1024, _num(v.get("app_memory"), 512) / 1024
    add(
        "Fargate: app tasks",
        f"{tasks} x {vcpu} vCPU / {mem} GB x {h} h (x86)",
        tasks * h * (vcpu * p.unit("fargate_vcpu_hour") + mem * p.unit("fargate_gb_hour")),
        ("fargate_vcpu_hour", "fargate_gb_hour"),
        False,
    )
    workers = _num(v.get("worker_desired_count"), 0)
    if workers:
        wv, wm = _num(v.get("worker_cpu"), 512) / 1024, _num(v.get("worker_memory"), 1024) / 1024
        add(
            "Fargate: worker tasks",
            f"{workers} x {wv} vCPU / {wm} GB x {h} h",
            workers * h * (wv * p.unit("fargate_vcpu_hour") + wm * p.unit("fargate_gb_hour")),
            ("fargate_vcpu_hour", "fargate_gb_hour"),
            False,
        )
    if v.get("research_schedule_enabled") is True:
        rv, rm = (
            _num(v.get("research_cpu"), 1024) / 1024,
            _num(v.get("research_memory"), 2048) / 1024,
        )
        run_h = u.research_runs * u.research_hours_per_run
        add(
            "Fargate: scheduled research",
            f"{u.research_runs} runs x {u.research_hours_per_run} h x {rv} vCPU / {rm} GB",
            run_h * (rv * p.unit("fargate_vcpu_hour") + rm * p.unit("fargate_gb_hour")),
            ("fargate_vcpu_hour", "fargate_gb_hour"),
            False,
        )
    # network
    nat = _num(v.get("nat_gateway_count"), 1)
    add("NAT gateways", f"{nat} x {h} h", nat * h * p.unit("nat_hour"), ("nat_hour",), True)
    add(
        "NAT data processed",
        f"{u.nat_gb} GB",
        p.cost("nat_gb", u.nat_gb),
        ("nat_gb",),
        False,
    )
    add(
        "Public IPv4 (NAT addresses)",
        f"{nat} x {h} h",
        nat * h * p.unit("public_ipv4_hour"),
        ("public_ipv4_hour",),
        True,
    )
    add("Load balancer (internal ALB)", f"{h} h", h * p.unit("alb_hour"), ("alb_hour",), True)
    add(
        "Load balancer capacity units",
        f"{u.alb_lcu} LCU x {h} h",
        u.alb_lcu * h * p.unit("alb_lcu_hour"),
        ("alb_lcu_hour",),
        False,
    )
    ca, us = u.canada_share, 1 - u.canada_share
    add(
        "CloudFront data out",
        f"{u.cloudfront_gb} GB ({ca:.0%} Canada edges, {us:.0%} US)",
        p.cost("cloudfront_gb_canada", u.cloudfront_gb * ca)
        + p.cost("cloudfront_gb_us", u.cloudfront_gb * us),
        ("cloudfront_gb_canada", "cloudfront_gb_us"),
        False,
    )
    add(
        "CloudFront HTTPS requests",
        f"{u.cloudfront_requests:,} requests",
        u.cloudfront_requests
        * (ca * p.unit("cloudfront_request_canada") + us * p.unit("cloudfront_request_us")),
        ("cloudfront_request_canada", "cloudfront_request_us"),
        False,
    )
    if v.get("enable_waf") is True:
        add(
            "WAF web ACL and rules",
            "1 web ACL + 3 rules",
            p.unit("waf_acl_month") + 3 * p.unit("waf_rule_month"),
            ("waf_acl_month", "waf_rule_month"),
            True,
        )
        add(
            "WAF requests",
            f"{u.cloudfront_requests:,} requests",
            u.cloudfront_requests * p.unit("waf_request"),
            ("waf_request",),
            False,
        )
    if v.get("route53_zone_id"):
        add(
            "Route 53 hosted zone",
            "1 zone",
            p.unit("route53_zone_month"),
            ("route53_zone_month",),
            True,
        )
    # database
    database = v.get("enable_database") is True
    if database:
        cls = str(v.get("db_instance_class") or "db.t4g.micro")
        az = "multi_az" if v.get("db_multi_az") is True else "single_az"
        key = f"rds_{cls.replace('.', '_')}_{az}"
        storage = Decimal(20)  # modules/database allocated_storage default, GiB
        add(
            "RDS PostgreSQL instance",
            f"{cls} {az.replace('_', '-')} x {h} h",
            h * p.unit(key),
            (key,),
            True,
        )
        skey = f"rds_gp3_{az}_gb_month"
        add(
            "RDS gp3 storage",
            f"{storage} GB ({az.replace('_', '-')})",
            storage * p.unit(skey),
            (skey,),
            True,
        )
        if u.db_extra_backup_gb:
            add(
                "RDS backup beyond the free allowance",
                f"{u.db_extra_backup_gb} GB",
                u.db_extra_backup_gb * p.unit("rds_backup_gb_month"),
                ("rds_backup_gb_month",),
                True,
            )
    app_secrets = v.get("app_secrets")
    secrets = (1 if database else 0) + (len(app_secrets) if isinstance(app_secrets, dict) else 0)
    if secrets:
        add(
            "Secrets Manager",
            f"{secrets} secret(s): RDS master user (priced as a normal secret) + app_secrets",
            secrets * p.unit("secret_month"),
            ("secret_month",),
            True,
        )
    # keys, storage, registry
    enable_release = v.get("enable_release") is True
    keys = kms_key_count(root, enable_release)
    add(
        "KMS keys",
        f"{keys} customer managed keys",
        keys * p.unit("kms_key_month"),
        ("kms_key_month",),
        True,
    )
    add(
        "KMS requests",
        f"{u.kms_requests:,} symmetric + {u.kms_asymmetric_requests:,} asymmetric",
        u.kms_requests * p.unit("kms_request")
        + u.kms_asymmetric_requests * p.unit("kms_asymmetric_request"),
        ("kms_request", "kms_asymmetric_request"),
        False,
    )
    add(
        "S3 storage and requests",
        f"{u.s3_gb} GB, {u.s3_puts:,} PUT, {u.s3_gets:,} GET",
        p.cost("s3_standard_gb_month", u.s3_gb)
        + u.s3_puts * p.unit("s3_put_request")
        + u.s3_gets * p.unit("s3_get_request"),
        ("s3_standard_gb_month", "s3_put_request", "s3_get_request"),
        True,
    )
    add(
        "ECR image storage",
        f"{u.ecr_gb} GB",
        u.ecr_gb * p.unit("ecr_gb_month"),
        ("ecr_gb_month",),
        True,
    )
    # observability and audit
    retention_months = _num(v.get("log_retention_days"), 30) / 30
    insights = v.get("container_insights") not in (None, "disabled")
    log_gb = u.app_log_gb + (u.insights_log_gb if insights else 0)
    add(
        "CloudWatch Logs",
        f"{log_gb} GB ingested (app{' + Container Insights' if insights else ''}), "
        f"{log_gb * retention_months:.1f} GB kept",
        p.cost("logs_ingest_gb", log_gb)
        + log_gb * retention_months * p.unit("logs_storage_gb_month"),
        ("logs_ingest_gb", "logs_storage_gb_month"),
        False,
    )
    if v.get("enable_flow_logs") is True:
        add(
            "VPC flow logs (REJECT)",
            f"{u.flow_log_gb} GB vended logs",
            p.cost("vended_logs_gb", u.flow_log_gb)
            + u.flow_log_gb * retention_months * p.unit("logs_storage_gb_month"),
            ("vended_logs_gb", "logs_storage_gb_month"),
            False,
        )
    alarms = alarm_count(root, database)
    add(
        "CloudWatch alarms",
        f"{alarms} standard alarms",
        alarms * p.unit("alarm_month"),
        ("alarm_month",),
        True,
    )
    metrics = Decimal(1)  # the ERROR log metric filter
    if insights:
        metrics += u.insights_metrics
    add(
        "CloudWatch metrics",
        f"{metrics} custom metrics",
        p.cost("metric_month", metrics),
        ("metric_month",),
        True,
    )
    add(
        "CloudTrail data events",
        f"{u.trail_data_events:,} events (management events: first trail, no charge)",
        u.trail_data_events * p.unit("cloudtrail_data_event"),
        ("cloudtrail_data_event",),
        False,
    )
    return Estimate(
        environment=env,
        lines=lines,
        budget_usd=_num(v.get("monthly_budget_usd"), 0),
        inputs={
            k: v.get(k)
            for k in (
                "app_mode",
                "app_cpu",
                "app_memory",
                "app_desired_count",
                "nat_gateway_count",
                "enable_database",
                "db_instance_class",
                "db_multi_az",
                "enable_waf",
                "enable_flow_logs",
                "container_insights",
                "log_retention_days",
                "research_schedule_enabled",
                "monthly_budget_usd",
            )
        },
        usage=u.describe(),
        snapshot=prices.snapshot,
    )


def render(est: Estimate) -> str:
    rows = [f"Estimated AWS cost, {est.environment} (USD a month, list prices; not a quote)"]
    for ln in est.lines:
        mark = "" if ln.idle else " *"
        rows.append(
            f"  {ln.usd.quantize(CENT, ROUND_HALF_UP):>9}  {ln.component}{mark}: {ln.detail}"
        )
    rows.append(f"  {est.running:>9}  running (one task live, the usage assumptions below)")
    rows.append(f"  {est.idle:>9}  idle floor (no task running: lines without *)")
    if est.budget_usd:
        headroom = (est.budget_usd - est.running).quantize(CENT, ROUND_HALF_UP)
        rows.append(
            f"  {est.budget_usd:>9}  budget alarm (monthly_budget_usd); headroom {headroom}"
        )
    rows.append(f"  prices retrieved {est.snapshot.get('retrieved')} from the AWS Price List")
    return "\n".join(rows)
