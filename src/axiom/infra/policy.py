"""Static checks for ``infra/terraform``: references (a subset of ``terraform validate``) and the
security and cost rules the brief asks for. Each finding names a rule, a file and a line.

    uv run axiom infra check                       # the configuration
    uv run axiom infra check --plan plan.json      # plus a plan from infra/scripts/plan_offline.sh

What this cannot do: know the AWS provider's schema (an unknown argument passes here and fails in
``terraform validate``), evaluate most expressions, or know what AWS accepts. Those need
Terraform and, for the last, an AWS account (docs/CLOUD.md). Several rules key on this
repository's own names (the ``keys`` module, the ``data`` route table); they check this
configuration, not Terraform in general.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from axiom.infra.hcl import (
    Block,
    HclError,
    literal,
    meta_references,
    parse,
    references,
    split_top,
)

ERROR, WARNING = "error", "warning"
META_ARGS = {"source", "version", "count", "for_each", "providers", "depends_on"}
PQ_ALB_POLICIES = {
    "ELBSecurityPolicy-TLS13-1-2-Res-PQ-2025-09",
    "ELBSecurityPolicy-TLS13-1-3-PQ-2025-09",
}
VIEWER_TLS_ALLOWED = {"TLSv1.2_2021", "TLSv1.2_2025", "TLSv1.3_2025"}
RDS_CAS = {"rds-ca-ecc384-g1", "rds-ca-rsa2048-g1", "rds-ca-rsa4096-g1"}
CACHING_DISABLED = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"
# The only places a managed policy may be attached, and why (docs/CLOUD.md).
MANAGED_POLICY_ALLOWED = {
    "arn:aws:iam::aws:policy/AdministratorAccess": "aws_iam_role.deploy",  # reviewed env only
    "arn:aws:iam::aws:policy/ReadOnlyAccess": "aws_iam_role.plan",
}
WILDCARD_RESOURCE_ACTIONS = {"ecr:GetAuthorizationToken"}
READ_ONLY_ACCESS = "arn:aws:iam::aws:policy/ReadOnlyAccess"
# ReadOnlyAccess reads data as well as configuration (objects, log events, secret values, WAF
# request samples with their headers); a role holding it must be denied these.
READ_ONLY_DENIES = {
    "s3:GetObject",
    "logs:GetLogEvents",
    "secretsmanager:GetSecretValue",
    "wafv2:GetSampledRequests",
}
PLACEHOLDER_SECRETS = {"dry-run-placeholder"}  # infra/terraform/dryrun only
SECRET_PATTERNS = (
    (re.compile(r"AKIA[0-9A-Z]{16}"), "an AWS access key id"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "a private key"),
    (
        re.compile(r"(?i)\b(password|secret_key|access_key|client_secret)\s*=\s*\"([^\"]+)\""),
        "a literal secret",
    ),
)
SECRETISH_ENV = re.compile(r"(?i)(KEY|SECRET|TOKEN|PASSWORD|CREDENTIAL)")
ALIASES = re.compile(r"configuration_aliases\s*=\s*\[([^\]]*)\]")
# Stack variables that set what AWS bills; each needs an upper bound by validation.
COST_VARIABLES = (
    "nat_gateway_count",
    "app_cpu",
    "app_memory",
    "app_desired_count",
    "worker_cpu",
    "worker_memory",
    "worker_desired_count",
    "research_cpu",
    "research_memory",
    "db_instance_class",
    "db_backup_retention_days",
    "log_retention_days",
    "price_class",
    "waf_rate_limit",
    "monthly_budget_usd",
)

RULES: dict[str, str] = {
    "REF-1": "every var., local., data., module. and resource reference resolves in its module",
    "REF-2": "module calls pass only declared variables and every required one; sources exist",
    "REF-3": "count.index and each.* appear only in blocks that set count or for_each",
    "REF-4": "variable files set only declared variables and every required one",
    "REF-5": "declared variables are used (warning)",
    "REF-6": "provider aliases are declared where used and passed by every module call",
    "REF-7": "no two blocks or locals share an address",
    "TF-1": "Terraform and the AWS provider versions are pinned",
    "TF-2": "the stack is held to ca-central-1",
    "S3-1": "every bucket is private, versioned, encrypted, owner-enforced and TLS-only",
    "S3-2": "Object Lock is off by default and needs a recorded approval",
    "RDS-1": "the database is private, encrypted, IAM-authenticated, backed up, managed password",
    "RDS-2": "the database requires TLS 1.3 and never logs statement text",
    "KMS-1": "symmetric keys rotate; asymmetric keys sign only; all keep a deletion window",
    "KMS-2": "an ML-DSA-65 signing key exists for receipts, checkpoints and manifests",
    "NET-1": "no inbound rule is open to the internet; outbound to the internet is HTTPS only",
    "NET-2": "no public addresses, an empty default security group, a data tier with no route out",
    "ALB-1": "the load balancer is internal, drops invalid headers and writes access logs",
    "ALB-2": "HTTPS with a post-quantum hybrid policy at the listener, HTTPS to the tasks",
    "CF-1": "viewers are HTTPS only with a TLS 1.2+ policy on a custom certificate",
    "CF-2": "/v1/* is never cached at the edge; origins are private (VPC origin)",
    "CF-3": "the viewer certificate and a CLOUDFRONT web ACL are created in us-east-1",
    "ECS-1": "services have no shell access, no public addresses and roll back failed deploys",
    "ECS-2": "containers are unprivileged, drop capabilities and take secrets from a store",
    "ECS-3": "images are deployed by digest from an immutable repository",
    "IAM-1": "no wildcard or Not* grants; wildcard resources only where AWS requires them",
    "IAM-2": "managed policies only where docs/CLOUD.md says why; read-only reads no data",
    "IAM-3": "GitHub federation checks the audience and the repository",
    "LOG-1": "log groups keep a retention and a KMS key; no cookies or WAF request samples",
    "OPS-1": "a spend budget, a validated multi-Region trail and an encrypted alert topic exist",
    "COST-1": "cost-setting variables are bounded; images expire; scheduled jobs cannot fan out",
    "ENV-1": "production runs the pilot build with a database, deletion protection and WAF",
    "SEC-1": "no access keys, private keys or literal passwords in the configuration",
    "PLAN-1": "a plan (when given) keeps the database private and the load balancer internal",
}


@dataclass
class Finding:
    rule: str
    severity: str
    where: str
    message: str


@dataclass
class Module:
    path: Path
    files: list[Path]
    top: list[Block] = field(default_factory=list)

    def blocks(self, block_type: str) -> list[Block]:
        return [b for b in self.top if b.type == block_type]

    def resources(self, rtype: str | None = None) -> list[Block]:
        return [b for b in self.blocks("resource") if rtype is None or b.labels[0] == rtype]

    def data(self, dtype: str | None = None) -> list[Block]:
        return [b for b in self.blocks("data") if dtype is None or b.labels[0] == dtype]

    @property
    def variables(self) -> dict[str, Block]:
        return {b.labels[0]: b for b in self.blocks("variable")}

    @property
    def outputs(self) -> dict[str, Block]:
        return {b.labels[0]: b for b in self.blocks("output")}

    @property
    def calls(self) -> dict[str, Block]:
        return {b.labels[0]: b for b in self.blocks("module")}

    @property
    def locals(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for b in self.blocks("locals"):
            out.update(b.attrs)
        return out

    def declared_aliases(self) -> set[str]:
        """The module's configuration_aliases: what every caller must pass in."""
        out: set[str] = set()
        for tf in self.blocks("terraform"):
            for req in tf.children("required_providers"):
                for expr in req.attrs.values():
                    m = ALIASES.search(expr)
                    if m:
                        out.update(re.findall(r"aws\.([\w-]+)", m.group(1)))
        return out

    def provider_aliases(self) -> set[str]:
        """Aliases this module may use: its own provider blocks and its configuration_aliases."""
        own = {str(b.value("alias")) for b in self.blocks("provider") if "alias" in b.attrs}
        return own | self.declared_aliases()


@dataclass
class Report:
    root: str
    modules: list[str]
    findings: list[Finding]
    inventory: dict[str, dict[str, int]]
    plan: dict[str, Any] | None = None

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == ERROR]

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_json(self) -> str:
        return json.dumps(
            {
                "root": self.root,
                "ok": self.ok,
                "modules": self.modules,
                "errors": len(self.errors),
                "warnings": len(self.findings) - len(self.errors),
                "findings": [asdict(f) for f in self.findings],
                "inventory": self.inventory,
                "plan": self.plan,
                "rules": RULES,
            },
            indent=2,
            sort_keys=True,
        )


def _display(root: Path, path: Path) -> str:
    try:
        return str(path.relative_to(root.parent.parent))
    except ValueError:
        return str(path)


def load(root: Path) -> list[Module]:
    modules: list[Module] = []
    for directory in sorted({p.parent for p in root.rglob("*.tf")}):
        parts = directory.relative_to(root).parts
        if "dryrun" in parts or ".terraform" in parts:
            continue
        files = sorted(directory.glob("*.tf"))
        m = Module(directory, files)
        for f in files:
            m.top.extend(parse(f.read_text(), _display(root, f)).blocks)
        modules.append(m)
    return modules


def _exprs(block: Block) -> Iterator[tuple[Block, str, str]]:
    for b in block.walk():
        for name, expr in b.attrs.items():
            yield b, name, expr


def _lit(block: Block | None, name: str) -> object:
    return block.value(name) if block is not None else None


def _items(expr: str) -> list[object]:
    """Literal values of a list expression's elements (UNKNOWN for the others)."""
    e = expr.strip()
    parts = split_top(e[1:-1]) if e.startswith("[") and e.endswith("]") else [e]
    return [literal(p) for p in parts]


def _conditions(var: Block | None) -> str:
    if var is None:
        return ""
    return " ".join(c.attrs.get("condition", "") for c in var.children("validation"))


def _resource_ref(expr: str, rtype: str, name: str) -> bool:
    return re.search(rf"(?<![\w.]){re.escape(rtype)}\.{re.escape(name)}\b", expr) is not None


class _Checks:
    def __init__(self, root: Path, modules: list[Module]) -> None:
        self.root = root
        self.modules = modules
        self.by_path = {m.path.resolve(): m for m in modules}
        self.stack = next((m for m in modules if m.path.name == "stack"), None)
        self.findings: list[Finding] = []

    def fail(self, rule: str, where: str, message: str, severity: str = ERROR) -> None:
        self.findings.append(Finding(rule, severity, where, message))

    def child(self, parent: Module, call: Block) -> Module | None:
        source = literal(call.attrs.get("source", '""'))
        if not isinstance(source, str) or not source.startswith("."):
            return None
        return self.by_path.get((parent.path / source).resolve())

    def all(self, rtype: str) -> Iterator[tuple[Module, Block]]:
        for m in self.modules:
            for b in m.resources(rtype):
                yield m, b

    def where(self, m: Module | None) -> str:
        return _display(self.root, m.path if m else self.root)

    # -- references --------------------------------------------------------------------------

    def references(self) -> None:
        for m in self.modules:
            variables, locals_, calls = m.variables, m.locals, m.calls
            resources = {".".join(b.labels) for b in m.resources()}
            datas = {".".join(b.labels) for b in m.data()}
            used_vars: set[str] = set()
            for top in m.top:
                for b, name, expr in _exprs(top):
                    where = b.where(name)
                    for ref in references(expr):
                        if ref.kind == "var":
                            used_vars.add(ref.name)
                            if ref.name not in variables:
                                self.fail("REF-1", where, f"undeclared variable var.{ref.name}")
                        elif ref.kind == "local" and ref.name not in locals_:
                            self.fail("REF-1", where, f"undeclared local.{ref.name}")
                        elif ref.kind == "resource" and ref.name not in resources:
                            self.fail("REF-1", where, f"no resource {ref.name} in this module")
                        elif ref.kind == "data" and ref.name not in datas:
                            self.fail("REF-1", where, f"no data.{ref.name} in this module")
                        elif ref.kind == "module":
                            call = calls.get(ref.name)
                            if call is None:
                                self.fail("REF-1", where, f"no module {ref.name!r}")
                                continue
                            child = self.child(m, call)
                            if child and ref.attr and ref.attr not in child.outputs:
                                self.fail(
                                    "REF-1", where, f"module.{ref.name} has no output {ref.attr!r}"
                                )
                    used = meta_references(expr)
                    if not used:
                        continue
                    if top.type in ("locals", "output", "variable", "provider", "terraform"):
                        self.fail("REF-3", where, f"{'/'.join(sorted(used))} in a {top.type} block")
                    elif top.type in ("resource", "data", "module"):
                        if "count" in used and "count" not in top.attrs:
                            self.fail("REF-3", where, f"count.index without count: {top.address}")
                        if "each" in used and "for_each" not in top.attrs:
                            self.fail("REF-3", where, f"each.* without for_each: {top.address}")
            for name, call in calls.items():
                child = self.child(m, call)
                if child is None:
                    source = call.attrs.get("source", "?")
                    self.fail("REF-2", call.where("source"), f"module {name}: {source} not found")
                    continue
                for arg in call.attrs:
                    if arg not in META_ARGS and arg not in child.variables:
                        self.fail(
                            "REF-2",
                            call.where(arg),
                            f"module {name}: no variable {arg!r} in {self.where(child)}",
                        )
                for var_name, var in child.variables.items():
                    if "default" not in var.attrs and var_name not in call.attrs:
                        self.fail("REF-2", call.where(), f"module {name}: {var_name!r} is required")
            for var_name, var in variables.items():
                if var_name not in used_vars:
                    self.fail("REF-5", var.where(), f"variable {var_name!r} is never used", WARNING)

    def providers(self) -> None:
        for m in self.modules:
            available = m.provider_aliases()
            for top in m.top:
                expr = top.attrs.get("provider") if top.type in ("resource", "data") else None
                if expr is None:
                    continue
                alias = re.fullmatch(r"aws\.([\w-]+)", expr.strip())
                if alias is None or alias.group(1) not in available:
                    self.fail("REF-6", top.where("provider"), f"{top.address}: {expr} undeclared")
            for name, call in m.calls.items():
                child = self.child(m, call)
                if child is None:
                    continue
                mapping = call.attrs.get("providers", "")
                passed = dict(re.findall(r"aws\.([\w-]+)\s*=\s*aws\.([\w-]+)", mapping))
                for needed in sorted(child.declared_aliases()):
                    if needed not in passed:
                        self.fail("REF-6", call.where(), f"module {name}: pass aws.{needed}")
                    elif passed[needed] not in available:
                        self.fail(
                            "REF-6",
                            call.where("providers"),
                            f"module {name}: aws.{passed[needed]} is not configured here",
                        )

    def duplicates(self) -> None:
        for m in self.modules:
            seen: Counter[str] = Counter()
            first: dict[str, Block] = {}
            for top in m.top:
                if top.type in ("resource", "data", "module", "variable", "output"):
                    seen[top.address] += 1
                    first.setdefault(top.address, top)
            local_names: Counter[str] = Counter()
            for b in m.blocks("locals"):
                local_names.update(list(b.attrs))
            for key, n in seen.items():
                if n > 1:
                    self.fail("REF-7", first[key].where(), f"{key} is declared {n} times")
            for key, n in local_names.items():
                if n > 1:
                    self.fail("REF-7", self.where(m), f"local.{key} is declared {n} times")

    def tfvars(self) -> None:
        if self.stack is None:
            return
        for tfvars in sorted((self.root / "envs").glob("*/terraform.tfvars")):
            values = parse(tfvars.read_text(), _display(self.root, tfvars))
            for key in values.attrs:
                if key not in self.stack.variables:
                    self.fail("REF-4", values.where(key), f"{key!r} is not a stack variable")
            for key, var in self.stack.variables.items():
                if "default" not in var.attrs and key not in values.attrs:
                    self.fail("REF-4", values.where(), f"required variable {key!r} is not set")
        for backend in sorted((self.root / "envs").glob("*/backend.hcl")):
            values = parse(backend.read_text(), _display(self.root, backend))
            for key in ("bucket", "key", "region"):
                if key not in values.attrs:
                    self.fail("REF-4", values.where(), f"backend configuration needs {key}")

    # -- versions and Region ----------------------------------------------------------------

    def versions(self) -> None:
        for m in self.modules:
            if m.path.name not in ("stack", "bootstrap"):
                continue
            tfs = m.blocks("terraform")
            if not any("required_version" in tf.attrs for tf in tfs):
                self.fail("TF-1", self.where(m), "set required_version")
            pinned = any(
                re.search(r'version\s*=\s*"\d+\.\d+\.\d+"', req.attrs.get("aws", ""))
                for tf in tfs
                for req in tf.children("required_providers")
            )
            if not pinned:
                self.fail("TF-1", self.where(m), "pin the AWS provider to an exact version")
        if self.stack is not None:
            region = self.stack.variables.get("region")
            if '"ca-central-1"' not in _conditions(region):
                self.fail("TF-2", self.where(self.stack), "hold var.region to ca-central-1")

    # -- storage, database, keys ------------------------------------------------------------

    def s3(self) -> None:
        for m, bucket in self.all("aws_s3_bucket"):
            name = bucket.labels[1]

            def companion(rtype: str, m: Module = m, name: str = name) -> Block | None:
                for r in m.resources(rtype):
                    if _resource_ref(r.attrs.get("bucket", ""), "aws_s3_bucket", name):
                        return r
                return None

            addr = bucket.address
            pab = companion("aws_s3_bucket_public_access_block")
            flags = (
                "block_public_acls",
                "block_public_policy",
                "ignore_public_acls",
                "restrict_public_buckets",
            )
            if pab is None or any(_lit(pab, f) is not True for f in flags):
                self.fail("S3-1", bucket.where(), f"{addr}: public access block, all four true")
            ver = companion("aws_s3_bucket_versioning")
            if ver is None or _lit(ver.child("versioning_configuration"), "status") != "Enabled":
                self.fail("S3-1", bucket.where(), f"{addr}: versioning Enabled")
            if companion("aws_s3_bucket_server_side_encryption_configuration") is None:
                self.fail("S3-1", bucket.where(), f"{addr}: default encryption")
            if companion("aws_s3_bucket_ownership_controls") is None:
                self.fail("S3-1", bucket.where(), f"{addr}: ownership controls")
            pol = companion("aws_s3_bucket_policy")
            docs = {b.labels[1]: b for b in m.data("aws_iam_policy_document")}
            doc = None
            if pol is not None:
                policy_expr = pol.attrs.get("policy", "")
                dm = re.search(r"data\.aws_iam_policy_document\.([\w-]+)", policy_expr)
                doc = docs.get(dm.group(1)) if dm else None
            statements = doc.children("statement") if doc else []
            tls_only = any(
                _lit(s, "effect") == "Deny"
                and '"aws:SecureTransport"'
                in " ".join(c.attrs.get("variable", "") for c in s.children("condition"))
                for s in statements
            )
            if not tls_only:
                self.fail("S3-1", bucket.where(), f"{addr}: bucket policy denying non-TLS requests")
            if _lit(bucket, "object_lock_enabled") is True:
                self.fail("S3-2", bucket.where("object_lock_enabled"), "Object Lock by a literal")
            if _lit(bucket, "force_destroy") is True:
                self.fail("S3-1", bucket.where("force_destroy"), "force_destroy deletes versions")
        for _, acl in self.all("aws_s3_bucket_acl"):
            self.fail("S3-1", acl.where(), f"{acl.address}: no bucket ACLs")
        if self.stack is not None:
            lock = self.stack.variables.get("audit_object_lock")
            default = lock.attrs.get("default", "") if lock else ""
            if not re.search(r"enabled\s*=\s*false", default) or "approval" not in _conditions(
                lock
            ):
                self.fail(
                    "S3-2", self.where(self.stack), "audit Object Lock: off, approval to enable"
                )

    def rds(self) -> None:
        expect = {
            "publicly_accessible": False,
            "storage_encrypted": True,
            "iam_database_authentication_enabled": True,
            "manage_master_user_password": True,
            "skip_final_snapshot": False,
            "copy_tags_to_snapshot": True,
        }
        want_params = (
            ("rds.force_ssl", "1"),
            ("ssl_min_protocol_version", "TLSv1.3"),
            ("log_statement", "none"),
            ("log_min_duration_statement", "-1"),
        )
        for m, db in self.all("aws_db_instance"):
            for attr, want in expect.items():
                if _lit(db, attr) is not want:
                    self.fail(
                        "RDS-1", db.where(attr), f"{db.address}: {attr} = {str(want).lower()}"
                    )
            for attr in ("kms_key_id", "backup_retention_period", "deletion_protection"):
                if attr not in db.attrs:
                    self.fail("RDS-1", db.where(), f"{db.address}: set {attr}")
            if _lit(db, "ca_cert_identifier") not in RDS_CAS:
                self.fail(
                    "RDS-1", db.where("ca_cert_identifier"), f"{db.address}: pin a current CA"
                )
            if "password" in db.attrs:
                self.fail("RDS-1", db.where("password"), "no password: manage_master_user_password")
            if _lit(db, "backup_retention_period") == 0 or _lit(db, "deletion_protection") is False:
                self.fail("RDS-1", db.where(), f"{db.address}: backups/protection literally off")
            params = {
                str(literal(p.attrs.get("name", '""'))): str(literal(p.attrs.get("value", '""')))
                for g in m.resources("aws_db_parameter_group")
                for p in g.children("parameter")
            }
            for pname, value in want_params:
                if params.get(pname) != value:
                    self.fail("RDS-2", db.where(), f"parameter group: {pname} = {value}")

    def kms(self) -> None:
        ml_dsa = False
        for _, key in self.all("aws_kms_key"):
            spec = _lit(key, "customer_master_key_spec")
            window = _lit(key, "deletion_window_in_days")
            if not isinstance(window, int) or not 7 <= window <= 30:
                self.fail(
                    "KMS-1", key.where("deletion_window_in_days"), f"{key.address}: 7-30 days"
                )
            if spec in (None, "SYMMETRIC_DEFAULT"):
                if _lit(key, "enable_key_rotation") is not True:
                    self.fail("KMS-1", key.where("enable_key_rotation"), f"{key.address}: rotate")
            else:
                if _lit(key, "key_usage") != "SIGN_VERIFY":
                    self.fail("KMS-1", key.where("key_usage"), f"{key.address}: sign only")
                if _lit(key, "enable_key_rotation") is True:
                    self.fail("KMS-1", key.where("enable_key_rotation"), "asymmetric: no rotation")
            if spec == "ML_DSA_65" and _lit(key, "key_usage") == "SIGN_VERIFY":
                ml_dsa = True
        if not ml_dsa:
            self.fail("KMS-2", self.where(None), "no ML_DSA_65 SIGN_VERIFY key")

    # -- network and load balancer ----------------------------------------------------------

    def network(self) -> None:
        for _, rule in self.all("aws_vpc_security_group_ingress_rule"):
            if _lit(rule, "cidr_ipv4") == "0.0.0.0/0" or _lit(rule, "cidr_ipv6") == "::/0":
                self.fail("NET-1", rule.where(), f"{rule.address}: inbound from the internet")
        for _, sg in self.all("aws_security_group"):
            if sg.children("ingress") or sg.children("egress"):
                self.fail("NET-1", sg.where(), f"{sg.address}: use rule resources, not inline")
        for _, rule in self.all("aws_security_group_rule"):
            self.fail("NET-1", rule.where(), f"{rule.address}: use aws_vpc_security_group_*_rule")
        for _, rule in self.all("aws_vpc_security_group_egress_rule"):
            to_internet = (
                _lit(rule, "cidr_ipv4") == "0.0.0.0/0" or _lit(rule, "cidr_ipv6") == "::/0"
            )
            https = _lit(rule, "from_port") == 443 and _lit(rule, "to_port") == 443
            if to_internet and not (https and _lit(rule, "ip_protocol") == "tcp"):
                self.fail("NET-1", rule.where(), f"{rule.address}: internet egress only tcp/443")
        for _, subnet in self.all("aws_subnet"):
            if _lit(subnet, "map_public_ip_on_launch") is True:
                self.fail("NET-2", subnet.where(), f"{subnet.address}: no public addresses")
        defaults = [b for _, b in self.all("aws_default_security_group")]
        if not defaults or any(b.children("ingress") or b.children("egress") for b in defaults):
            self.fail("NET-2", self.where(None), "manage the default security group with no rules")
        for m, table in self.all("aws_route_table"):
            if table.labels[1] != "data":
                continue
            if table.children("route"):
                self.fail("NET-2", table.where(), "the data route table has no routes out")
            for route in m.resources("aws_route"):
                if _resource_ref(route.attrs.get("route_table_id", ""), "aws_route_table", "data"):
                    self.fail(
                        "NET-2", route.where(), f"{route.address}: route out of the data tier"
                    )

    def alb(self) -> None:
        for _, lb in self.all("aws_lb"):
            if _lit(lb, "internal") is not True:
                self.fail("ALB-1", lb.where("internal"), f"{lb.address}: internal = true")
            if _lit(lb, "drop_invalid_header_fields") is not True:
                self.fail("ALB-1", lb.where(), f"{lb.address}: drop_invalid_header_fields = true")
            if _lit(lb.child("access_logs"), "enabled") is not True:
                self.fail("ALB-1", lb.where(), f"{lb.address}: access logs enabled")
        for _, listener in self.all("aws_lb_listener"):
            if _lit(listener, "protocol") != "HTTPS":
                self.fail("ALB-2", listener.where("protocol"), f"{listener.address}: HTTPS only")
            if listener.attrs.get("ssl_policy") != "var.alb_ssl_policy":
                self.fail("ALB-2", listener.where(), f"{listener.address}: var.alb_ssl_policy")
        for _, tg in self.all("aws_lb_target_group"):
            health = tg.child("health_check")
            if _lit(tg, "protocol") != "HTTPS" or _lit(health, "protocol") != "HTTPS":
                self.fail("ALB-2", tg.where(), f"{tg.address}: HTTPS to the tasks and checks")
        if self.stack is not None:
            pol = self.stack.variables.get("alb_ssl_policy")
            allowed = set(re.findall(r'"(ELBSecurityPolicy-[\w.-]+)"', _conditions(pol)))
            if (
                pol is None
                or _lit(pol, "default") not in PQ_ALB_POLICIES
                or not allowed
                or not allowed <= PQ_ALB_POLICIES
            ):
                self.fail(
                    "ALB-2", self.where(self.stack), "alb_ssl_policy: PQ hybrid policies only"
                )

    # -- edge ---------------------------------------------------------------------------------

    def cloudfront(self) -> None:
        for m, dist in self.all("aws_cloudfront_distribution"):
            behaviours = dist.children("default_cache_behavior")
            behaviours += dist.children("ordered_cache_behavior")
            for beh in behaviours:
                if _lit(beh, "viewer_protocol_policy") not in ("redirect-to-https", "https-only"):
                    self.fail("CF-1", beh.where("viewer_protocol_policy"), "viewers use HTTPS")
            cert = dist.child("viewer_certificate")
            if (
                cert is None
                or _lit(cert, "cloudfront_default_certificate") is True
                or "acm_certificate_arn" not in cert.attrs
            ):
                self.fail("CF-1", dist.where(), "use an ACM certificate (the default allows TLSv1)")
            elif cert.attrs.get("minimum_protocol_version", "").startswith("var."):
                var = self.stack.variables.get("viewer_min_tls") if self.stack else None
                allowed = set(re.findall(r'"(TLSv[\w.]+)"', _conditions(var)))
                if not allowed or not allowed <= VIEWER_TLS_ALLOWED:
                    self.fail("CF-1", dist.where(), "viewer_min_tls allows TLS 1.2+ policies only")
            elif _lit(cert, "minimum_protocol_version") not in VIEWER_TLS_ALLOWED:
                self.fail("CF-1", cert.where(), "minimum_protocol_version is TLS 1.2 or later")
            if cert is not None and "acm_certificate_arn" in cert.attrs:
                self.viewer_certificate_region(m, cert.attrs["acm_certificate_arn"])
            api = [
                b
                for b in dist.children("ordered_cache_behavior")
                if _lit(b, "path_pattern") == "/v1/*"
            ]
            policy = api[0].attrs.get("cache_policy_id", "") if api else ""
            if policy.startswith("local."):
                policy = m.locals.get(policy.removeprefix("local."), policy)
            if not api or literal(policy) != CACHING_DISABLED:
                self.fail("CF-2", dist.where(), "/v1/* uses the CachingDisabled policy")
            origins = dist.children("origin")
            if not origins or any(
                o.child("custom_origin_config") or not o.child("vpc_origin_config") for o in origins
            ):
                self.fail("CF-2", dist.where(), "every origin is a VPC origin")
            log = dist.child("logging_config")
            if log is not None and _lit(log, "include_cookies") is not False:
                self.fail("LOG-1", log.where(), "do not log cookies")
        for _, acl in self.all("aws_wafv2_web_acl"):
            if _lit(acl, "scope") == "CLOUDFRONT" and acl.attrs.get("provider") != "aws.us_east_1":
                self.fail("CF-3", acl.where(), f"{acl.address}: CLOUDFRONT ACLs live in us-east-1")
            for vis in (b for b in acl.walk() if b.type == "visibility_config"):
                if _lit(vis, "sampled_requests_enabled") is not False:
                    self.fail(
                        "LOG-1", vis.where(), "WAF request samples keep headers: sample nothing"
                    )

    def viewer_certificate_region(self, edge: Module, expr: str) -> None:
        """Follow the distribution's certificate argument to the resources that make it."""
        sources: list[tuple[Module, str]] = [(edge, expr)]
        certs: list[Block] = []
        for _ in range(4):  # enough for this repository's module nesting
            next_sources: list[tuple[Module, str]] = []
            for m, e in sources:
                for ref in references(e):
                    if ref.kind == "resource" and ref.name.startswith("aws_acm_certificate"):
                        certs += [b for b in m.resources() if ".".join(b.labels) == ref.name]
                    elif ref.kind == "var":
                        for parent in self.modules:
                            for caller in parent.calls.values():
                                if self.child(parent, caller) is m and ref.name in caller.attrs:
                                    next_sources.append((parent, caller.attrs[ref.name]))
                    elif ref.kind == "module" and ref.attr:
                        call = m.calls.get(ref.name)
                        child = self.child(m, call) if call else None
                        out = child.outputs.get(ref.attr) if child else None
                        if child is not None and out is not None:
                            next_sources.append((child, out.attrs.get("value", "")))
            sources = next_sources
        if not certs:
            self.fail("CF-3", self.where(edge), "cannot trace the viewer certificate to ACM")
        for cert in certs:
            if cert.attrs.get("provider") != "aws.us_east_1":
                self.fail("CF-3", cert.where(), f"{cert.address}: CloudFront needs us-east-1")

    # -- compute ------------------------------------------------------------------------------

    def ecs(self) -> None:
        for _, svc in self.all("aws_ecs_service"):
            if _lit(svc, "enable_execute_command") is not False:
                self.fail("ECS-1", svc.where(), f"{svc.address}: enable_execute_command = false")
            net = svc.child("network_configuration")
            if net is None or _lit(net, "assign_public_ip") is not False:
                self.fail("ECS-1", svc.where(), f"{svc.address}: assign_public_ip = false")
            cb = svc.child("deployment_circuit_breaker")
            if cb is None or _lit(cb, "rollback") is not True:
                self.fail("ECS-1", svc.where(), f"{svc.address}: circuit breaker with rollback")
        for m, td in self.all("aws_ecs_task_definition"):
            text = td.attrs.get("container_definitions", "")
            context = text + " " + " ".join(m.locals.values())
            if re.search(r"privileged\s*=\s*true", context):
                self.fail("ECS-2", td.where("container_definitions"), f"{td.address}: privileged")
            if not re.search(r'drop\s*=\s*\[\s*"ALL"\s*\]', context):
                self.fail("ECS-2", td.where(), f"{td.address}: drop all Linux capabilities")
            env_names = re.findall(r'\{\s*name\s*=\s*"([^"]+)"\s*,\s*value\s*=', context)
            for env_name in env_names:
                if SECRETISH_ENV.search(env_name):
                    self.fail("ECS-2", td.where(), f"{env_name}: pass secrets through `secrets`")
            if "local.image" not in text:
                self.fail("ECS-3", td.where("container_definitions"), f"{td.address}: local.image")
            if "@${var.image_digest}" not in m.locals.get("image", ""):
                self.fail("ECS-3", td.where(), "local.image must pin var.image_digest")
        for _, repo in self.all("aws_ecr_repository"):
            if _lit(repo, "image_tag_mutability") != "IMMUTABLE":
                self.fail("ECS-3", repo.where(), f"{repo.address}: immutable tags")
        if self.stack is not None:
            if "sha256" not in _conditions(self.stack.variables.get("image_digest")):
                self.fail("ECS-3", self.where(self.stack), "image_digest accepts sha256 only")

    # -- identity -----------------------------------------------------------------------------

    def iam(self) -> None:
        for m in self.modules:
            key_policies = m.path.name in ("keys", "bootstrap")
            for doc in m.data("aws_iam_policy_document"):
                name = f"data.{'.'.join(doc.labels)}"
                for st in doc.walk():
                    if st.type == "statement" and (_lit(st, "effect") or "Allow") == "Allow":
                        self.statement(name, st, key_policies)
            for att in m.resources("aws_iam_role_policy_attachment"):
                arn = literal(att.attrs.get("policy_arn", '""'))
                role = re.sub(r"\.name$", "", att.attrs.get("role", ""))
                if MANAGED_POLICY_ALLOWED.get(str(arn)) != role:
                    self.fail("IAM-2", att.where("policy_arn"), f"{arn} on {role}: not allowed")
                elif arn == READ_ONLY_ACCESS:
                    missing = READ_ONLY_DENIES - self.denied_actions(m, role.split(".")[-1])
                    if missing:
                        self.fail("IAM-2", att.where(), f"{role}: deny {sorted(missing)} as well")

    def denied_actions(self, m: Module, role_name: str) -> set[str]:
        """Actions denied to a role by its inline policies in this module."""
        docs = {b.labels[1]: b for b in m.data("aws_iam_policy_document")}
        denied: set[str] = set()
        for pol in m.resources("aws_iam_role_policy"):
            if not _resource_ref(pol.attrs.get("role", ""), "aws_iam_role", role_name):
                continue
            dm = re.search(r"data\.aws_iam_policy_document\.([\w-]+)", pol.attrs.get("policy", ""))
            doc = docs.get(dm.group(1)) if dm else None
            for st in doc.children("statement") if doc else []:
                if _lit(st, "effect") == "Deny":
                    denied |= {str(a) for a in _items(st.attrs.get("actions", "[]"))}
        return denied

    def statement(self, name: str, st: Block, key_policy: bool) -> None:
        for attr in ("not_actions", "not_resources"):
            if attr in st.attrs:
                self.fail("IAM-1", st.where(attr), f"{name}: Allow with {attr}")
        actions = [a for a in _items(st.attrs.get("actions", "[]")) if isinstance(a, str)]
        resources = _items(st.attrs.get("resources", "[]"))
        principals = st.children("principals")
        identifiers = " ".join(p.attrs.get("identifiers", "") for p in principals)
        for action in actions:
            if action in ("*", "*:*"):
                self.fail("IAM-1", st.where("actions"), f"{name}: action {action!r}")
            elif action.endswith(":*"):
                root_grant = (
                    key_policy
                    and action == "kms:*"
                    and ("local.root" in identifiers or ":root" in identifiers)
                )
                if not root_grant:
                    self.fail("IAM-1", st.where("actions"), f"{name}: action {action!r}")
        if (
            "*" in resources
            and not key_policy
            and not principals
            and not set(actions) <= WILDCARD_RESOURCE_ACTIONS
        ):
            self.fail("IAM-1", st.where("resources"), f"{name}: resource '*' for {actions}")
        if "sts:AssumeRoleWithWebIdentity" in actions:
            variables = " ".join(c.attrs.get("variable", "") for c in st.children("condition"))
            if ":aud" not in variables or ":sub" not in variables:
                self.fail("IAM-3", st.where(), f"{name}: check aud and sub")

    # -- logs, operations, cost ---------------------------------------------------------------

    def operations(self) -> None:
        for _, group in self.all("aws_cloudwatch_log_group"):
            for attr in ("retention_in_days", "kms_key_id"):
                if attr not in group.attrs:
                    self.fail("LOG-1", group.where(), f"{group.address}: set {attr}")
        budgets = [b for _, b in self.all("aws_budgets_budget")]
        if not budgets:
            self.fail("OPS-1", self.where(None), "no spend budget")
        for budget in budgets:
            if not budget.children("notification"):
                self.fail("OPS-1", budget.where(), f"{budget.address}: notify on spend")
        trails = [b for _, b in self.all("aws_cloudtrail")]
        if not trails:
            self.fail("OPS-1", self.where(None), "no CloudTrail trail")
        for t in trails:
            if (
                _lit(t, "enable_log_file_validation") is not True
                or _lit(t, "is_multi_region_trail") is not True
                or "kms_key_id" not in t.attrs
            ):
                self.fail("OPS-1", t.where(), f"{t.address}: multi-Region, validated, KMS")
        for _, topic in self.all("aws_sns_topic"):
            if "kms_master_key_id" not in topic.attrs:
                self.fail("OPS-1", topic.where(), f"{topic.address}: encrypt the topic")

    def cost(self) -> None:
        if self.stack is not None:
            for name in COST_VARIABLES:
                var = self.stack.variables.get(name)
                if var is None or not var.children("validation"):
                    where = var.where() if var else self.where(self.stack)
                    self.fail("COST-1", where, f"bound {name} by validation")
        for m, repo in self.all("aws_ecr_repository"):
            if not any(
                _resource_ref(p.attrs.get("repository", ""), "aws_ecr_repository", repo.labels[1])
                for p in m.resources("aws_ecr_lifecycle_policy")
            ):
                self.fail("COST-1", repo.where(), f"{repo.address}: lifecycle policy")
        for _, schedule in self.all("aws_scheduler_schedule"):
            target = schedule.child("target")
            ecs = target.child("ecs_parameters") if target else None
            retry = target.child("retry_policy") if target else None
            retries = _lit(retry, "maximum_retry_attempts")
            if _lit(ecs, "task_count") != 1 or not isinstance(retries, int) or retries > 2:
                self.fail("COST-1", schedule.where(), f"{schedule.address}: 1 task, <= 2 retries")

    def secrets(self) -> None:
        for path in sorted(self.root.rglob("*")):
            if path.suffix not in (".tf", ".tfvars", ".hcl") or ".terraform" in path.parts:
                continue
            for n, line in enumerate(path.read_text().splitlines(), 1):
                for pattern, what in SECRET_PATTERNS:
                    hit = pattern.search(line)
                    if hit is None or (hit.lastindex == 2 and hit.group(2) in PLACEHOLDER_SECRETS):
                        continue
                    self.fail("SEC-1", f"{_display(self.root, path)}:{n}", f"looks like {what}")

    def environments(self) -> None:
        for tfvars in sorted((self.root / "envs").glob("*/terraform.tfvars")):
            values = parse(tfvars.read_text(), _display(self.root, tfvars))
            get = values.value
            digest = get("image_digest")
            if digest not in (None, "") and not (
                isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
            ):
                self.fail("ECS-3", values.where("image_digest"), "image_digest: empty or sha256")
            if get("region") not in (None, "ca-central-1"):
                self.fail("TF-2", values.where("region"), "region is ca-central-1")
            if get("environment") == "production":
                want = {
                    "app_mode": "pilot",
                    "deletion_protection": True,
                    "enable_database": True,
                    "enable_waf": True,
                    "enable_release": False,
                }
                for key, value in want.items():
                    if get(key) != value:
                        message = f"production: {key} = {json.dumps(value)}"
                        self.fail("ENV-1", values.where(key), message)


def check_plan(plan: dict[str, Any]) -> tuple[dict[str, Any], list[Finding]]:
    findings: list[Finding] = []
    changes = plan.get("resource_changes", [])
    actions = Counter("/".join(c["change"]["actions"]) for c in changes)
    types = Counter(c["type"] for c in changes)
    for c in changes:
        after = c.get("change", {}).get("after") or {}
        address = c.get("address", "?")
        if c["type"] == "aws_db_instance" and after.get("publicly_accessible") is not False:
            findings.append(Finding("PLAN-1", ERROR, address, "publicly_accessible must be false"))
        if c["type"] == "aws_lb" and after.get("internal") is not True:
            findings.append(Finding("PLAN-1", ERROR, address, "load balancer must be internal"))
        if (
            c["type"] == "aws_vpc_security_group_ingress_rule"
            and after.get("cidr_ipv4") == "0.0.0.0/0"
        ):
            findings.append(Finding("PLAN-1", ERROR, address, "inbound from the internet"))
    summary = {
        "resources": len(changes),
        "actions": dict(actions),
        "types": dict(sorted(types.items())),
    }
    return summary, findings


def inventory(root: Path, modules: list[Module]) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for m in modules:
        counts = Counter(b.labels[0] for b in m.resources())
        if counts:
            out[str(m.path.relative_to(root))] = dict(sorted(counts.items()))
    return out


def run(root: Path, plan_path: Path | None = None) -> Report:
    root = root.resolve()
    try:
        modules = load(root)
    except HclError as e:
        where = str(e).split(": ")[0]
        return Report(_display(root, root), [], [Finding("PARSE", ERROR, where, str(e))], {})
    checks = _Checks(root, modules)
    for step in (
        checks.references,
        checks.providers,
        checks.duplicates,
        checks.tfvars,
        checks.versions,
        checks.s3,
        checks.rds,
        checks.kms,
        checks.network,
        checks.alb,
        checks.cloudfront,
        checks.ecs,
        checks.iam,
        checks.operations,
        checks.cost,
        checks.secrets,
        checks.environments,
    ):
        step()
    findings = checks.findings
    plan_summary = None
    if plan_path is not None:
        plan_summary, plan_findings = check_plan(json.loads(plan_path.read_text()))
        findings += plan_findings
    findings.sort(key=lambda f: (f.severity != ERROR, f.rule, f.where))
    names = [str(m.path.relative_to(root)) for m in modules]
    return Report(_display(root, root), names, findings, inventory(root, modules), plan_summary)


def render(report: Report) -> str:
    lines = [f"Infrastructure check: {report.root} ({len(report.modules)} modules)"]
    total = sum(sum(c.values()) for c in report.inventory.values())
    lines.append(f"  resources declared: {total} across {len(report.inventory)} modules")
    for f in report.findings:
        lines.append(f"  {f.severity.upper():7} {f.rule:6} {f.where}: {f.message}")
    if report.plan:
        lines.append(
            f"  plan: {report.plan['resources']} resource changes {report.plan['actions']}"
        )
    clean = len(RULES) - len({f.rule for f in report.errors})
    lines.append(
        f"{'PASS' if report.ok else 'FAIL'}: {len(report.errors)} errors, "
        f"{len(report.findings) - len(report.errors)} warnings; "
        f"{clean}/{len(RULES)} rules without errors"
    )
    return "\n".join(lines)
