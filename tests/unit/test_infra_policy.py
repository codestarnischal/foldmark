"""The Terraform reader and the infrastructure rules (axiom.infra).

Every rule is shown to fire: each case copies infra/terraform, breaks one thing and expects that
rule's error. The repository's own configuration must pass with no findings at all.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from axiom.cli import main
from axiom.infra.hcl import UNKNOWN, HclError, Ref, literal, meta_references, parse, references
from axiom.infra.policy import RULES, WARNING, Report, check_plan, render, run
from axiom.paths import repo_root

TF = repo_root() / "infra" / "terraform"

# --- the reader -------------------------------------------------------------------------------


def test_parse_blocks_attributes_comments_heredocs_and_lines() -> None:
    text = """# a comment
resource "aws_s3_bucket" "this" {
  bucket = "a-${var.name}-b" // trailing comment
  tags = {
    Name = "x" # inside an object
  }
  lifecycle { prevent_destroy = true }
  /* a block
     comment */
  policy = <<-EOT
    {"a": "${var.x}", "b": "}"}
  EOT
  nested {
    deeper "label" {
      value = jsonencode({ a = "${local.k}" })
    }
  }
}
variable "v" { type = string }
"""
    root = parse(text, "t.tf")
    r, v = root.blocks
    assert (r.type, r.labels) == ("resource", ("aws_s3_bucket", "this"))
    assert r.attrs["bucket"] == '"a-${var.name}-b"'
    assert r.where("bucket") == "t.tf:3"
    assert r.where() == "t.tf:2"
    lifecycle = r.child("lifecycle")
    assert lifecycle is not None and lifecycle.value("prevent_destroy") is True
    assert r.attrs["policy"].startswith("<<-EOT") and r.attrs["policy"].rstrip().endswith("EOT")
    assert r.where("policy") == "t.tf:10"
    deeper = next(b for b in r.walk() if b.type == "deeper")
    assert deeper.labels == ("label",) and deeper.where("value") == "t.tf:15"
    assert (v.labels, v.attrs) == (("v",), {"type": "string"})
    assert v.address == "variable.v"


def test_literal_values() -> None:
    assert literal("true") is True and literal("false") is False and literal("null") is None
    assert literal("42") == 42 and literal("-1") == -1 and literal("1.5") == 1.5
    assert literal('"a"') == "a"
    assert literal('"a\\"b"') == 'a"b'
    assert literal('"$${escaped}"') == "${escaped}"
    assert literal('["a", 1, false]') == ["a", 1, False]
    assert literal('"${var.x}"') is UNKNOWN
    assert literal("var.x") is UNKNOWN
    assert literal('["a", var.b]') is UNKNOWN
    assert literal('"a" == "b"') is UNKNOWN


def test_references_skip_string_text_and_keep_interpolations() -> None:
    assert references('"text var.not_a_ref aws_s3_bucket.nope"') == []
    assert references('"$${var.escaped}"') == []
    assert references('"${var.a}-${local.b}"') == [Ref("var", "a"), Ref("local", "b")]
    assert references("module.db[0].endpoint") == [Ref("module", "db", "endpoint")]
    assert references("module.net.ids[0]") == [Ref("module", "net", "ids")]
    assert references("data.aws_iam_policy_document.x.json") == [
        Ref("data", "aws_iam_policy_document.x")
    ]
    assert references("aws_s3_bucket.this.id") == [Ref("resource", "aws_s3_bucket.this")]
    # a data source is not also read as a resource of the same type
    assert references("data.aws_s3_bucket.x.arn") == [Ref("data", "aws_s3_bucket.x")]
    assert references('"${jsonencode({ a = "q" })}" == var.z') == [Ref("var", "z")]
    assert meta_references("var.azs[count.index]") == {"count"}
    assert meta_references('"${each.key}"') == {"each"}
    assert meta_references('"count.index in text"') == set()


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('x = "unterminated\n', "newline in a string"),
        ('resource "a" "b" {\n  x = 1\n', "missing }"),
        ("x = 1\nx = 2\n", "duplicate attribute"),
        ("x = (1\n", "unclosed bracket"),
        ("x = <<EOT\nnever closed\n", "unterminated heredoc"),
        ("}\n", "unexpected }"),
    ],
)
def test_parse_errors_name_the_file_and_line(text: str, message: str) -> None:
    with pytest.raises(HclError, match=message) as e:
        parse(text, "bad.tf")
    assert str(e.value).startswith("bad.tf:")


# --- the repository's configuration -----------------------------------------------------------


def test_repository_configuration_passes_every_rule() -> None:
    report = run(TF)
    assert report.ok, render(report)
    assert report.findings == [], render(report)
    assert {"stack", "bootstrap", "modules/service", "modules/edge", "modules/keys"} <= set(
        report.modules
    )
    assert sum(sum(c.values()) for c in report.inventory.values()) >= 100
    # declarations, not instances: one for_each over the six purposes, plus the ML-DSA key
    assert report.inventory["modules/keys"]["aws_kms_key"] == 2


def _mutated(tmp_path: Path, file: str, old: str | None, new: str) -> Report:
    root = tmp_path / "infra" / "terraform"
    shutil.copytree(TF, root)
    path = root / file
    text = path.read_text()
    if old is None:
        text += new
    else:
        assert old in text, f"{file} no longer contains {old!r}: update this case"
        text = text.replace(old, new, 1)
    path.write_text(text)
    return run(root)


WORKER_CPU = """variable "worker_cpu" {
  type    = number
  default = 512
  validation {
    condition     = contains([256, 512, 1024, 2048], var.worker_cpu)
    error_message = "worker_cpu is one of 256, 512, 1024 or 2048 units."
  }
}"""

# (rule, file, text to replace or None to append, replacement)
MUTATIONS: list[tuple[str, str, str | None, str]] = [
    (
        "REF-1",
        "stack/main.tf",
        "module.certificates.viewer_certificate_arn",
        "module.certificates.viewer_cert_arn",
    ),
    (
        "REF-1",
        "modules/network/main.tf",
        "cidrsubnet(var.cidr, 8, count.index)",
        "cidrsubnet(var.cidr_block, 8, count.index)",
    ),
    (
        "REF-2",
        "stack/main.tf",
        'source             = "../modules/network"',
        'source             = "../modules/network"\n  bogus_argument     = 1',
    ),
    (
        "REF-2",
        "bootstrap/main.tf",
        '  purpose                = "Terraform state for the foldmark-${var.environment} stack"\n',
        "",
    ),
    (
        "REF-3",
        "modules/network/main.tf",
        'resource "aws_subnet" "public" {\n  count                   = local.az_count\n',
        'resource "aws_subnet" "public" {\n',
    ),
    (
        "REF-4",
        "envs/staging/terraform.tfvars",
        "enable_waf         = false\n",
        "enable_waf         = false\nbogus_setting      = 1\n",
    ),
    ("REF-4", "envs/staging/terraform.tfvars", "enable_waf         = false\n", ""),
    ("REF-6", "stack/main.tf", "    aws.us_east_1 = aws.us_east_1\n", ""),
    (
        "REF-7",
        "modules/bucket/variables.tf",
        'variable "purpose" {',
        'variable "purpose" {\n  type = string\n}\n\nvariable "purpose" {',
    ),
    ("TF-1", "stack/versions.tf", 'version = "6.75.0"', 'version = ">= 6.0"'),
    ("TF-2", "stack/variables.tf", 'var.region == "ca-central-1"', "length(var.region) > 0"),
    (
        "S3-1",
        "modules/bucket/main.tf",
        "block_public_policy     = true",
        "block_public_policy     = false",
    ),
    (
        "S3-1",
        "modules/bucket/main.tf",
        'variable = "aws:SecureTransport"',
        'variable = "aws:SourceIp"',
    ),
    (
        "S3-2",
        "stack/variables.tf",
        '    enabled  = false\n    mode     = "GOVERNANCE"',
        '    enabled  = true\n    mode     = "GOVERNANCE"',
    ),
    (
        "RDS-1",
        "modules/database/main.tf",
        "publicly_accessible                 = false",
        "publicly_accessible                 = true",
    ),
    ("RDS-2", "modules/database/main.tf", 'value        = "TLSv1.3"', 'value        = "TLSv1.2"'),
    (
        "KMS-1",
        "modules/keys/main.tf",
        "enable_key_rotation     = true",
        "enable_key_rotation     = false",
    ),
    (
        "KMS-2",
        "modules/keys/main.tf",
        'customer_master_key_spec = "ML_DSA_65"',
        'customer_master_key_spec = "ECC_NIST_P384"',
    ),
    ("NET-1", "modules/service/main.tf", "from_port         = 443", "from_port         = 0"),
    (
        "NET-2",
        "modules/network/main.tf",
        "map_public_ip_on_launch = false",
        "map_public_ip_on_launch = true",
    ),
    (
        "ALB-1",
        "modules/service/main.tf",
        "internal                   = true",
        "internal                   = false",
    ),
    (
        "ALB-2",
        "modules/service/main.tf",
        'protocol             = "HTTPS"',
        'protocol             = "HTTP"',
    ),
    (
        "ALB-2",
        "stack/variables.tf",
        'default = "ELBSecurityPolicy-TLS13-1-2-Res-PQ-2025-09"',
        'default = "ELBSecurityPolicy-TLS13-1-2-2021-06"',
    ),
    (
        "CF-1",
        "modules/edge/main.tf",
        'viewer_protocol_policy     = "redirect-to-https"',
        'viewer_protocol_policy     = "allow-all"',
    ),
    (
        "CF-2",
        "modules/edge/main.tf",
        '"4135ea2d-6df8-44a3-9df3-4b5a84be39ad"',
        '"658327ea-f89d-4fab-a63d-7e88639e58f6"',
    ),
    (
        "CF-3",
        "modules/certificates/main.tf",
        'resource "aws_acm_certificate" "viewer" {\n  provider          = aws.us_east_1\n',
        'resource "aws_acm_certificate" "viewer" {\n',
    ),
    (
        "ECS-1",
        "modules/service/main.tf",
        "enable_execute_command             = false",
        "enable_execute_command             = true",
    ),
    (
        "ECS-2",
        "modules/service/main.tf",
        'capabilities       = { drop = ["ALL"] }',
        "capabilities       = { drop = [] }",
    ),
    (
        "ECS-2",
        "modules/service/main.tf",
        '{ name = "FOLDMARK_LOG_FORMAT", value = "json" }',
        '{ name = "FOLDMARK_API_TOKEN", value = "json" }',
    ),
    (
        "ECS-3",
        "modules/service/main.tf",
        'image_tag_mutability = "IMMUTABLE"',
        'image_tag_mutability = "MUTABLE"',
    ),
    ("IAM-1", "modules/service/main.tf", 'actions   = ["s3:GetObject"]', 'actions   = ["s3:*"]'),
    (
        "IAM-2",
        "modules/ci/main.tf",
        "arn:aws:iam::aws:policy/ReadOnlyAccess",
        "arn:aws:iam::aws:policy/PowerUserAccess",
    ),
    (
        "IAM-2",
        "modules/ci/main.tf",
        "policy = data.aws_iam_policy_document.plan_no_data.json",
        "policy = data.aws_iam_policy_document.state_read.json",
    ),
    (
        "IAM-3",
        "modules/ci/main.tf",
        'variable = "${local.issuer}:aud"',
        'variable = "${local.issuer}:azp"',
    ),
    ("LOG-1", "modules/service/main.tf", "  retention_in_days = var.log_retention_days\n", ""),
    ("LOG-1", "modules/edge/main.tf", "include_cookies = false", "include_cookies = true"),
    (
        "LOG-1",
        "modules/edge/main.tf",
        "sampled_requests_enabled   = false",
        "sampled_requests_enabled   = true",
    ),
    (
        "IAM-2",
        "modules/ci/main.tf",
        '"wafv2:GetSampledRequests", # request samples',
        "# request samples",
    ),
    (
        "OPS-1",
        "modules/operations/main.tf",
        "enable_log_file_validation    = true",
        "enable_log_file_validation    = false",
    ),
    (
        "COST-1",
        "modules/service/main.tf",
        "maximum_retry_attempts = 0",
        "maximum_retry_attempts = 10",
    ),
    (
        "COST-1",
        "stack/variables.tf",
        WORKER_CPU,
        'variable "worker_cpu" {\n  type    = number\n  default = 512\n}',
    ),
    (
        "ENV-1",
        "envs/production/terraform.tfvars",
        "enable_waf         = true",
        "enable_waf         = false",
    ),
    ("SEC-1", "modules/network/main.tf", None, "\n# " + "AKIA" + "Q" * 16 + "\n"),
    ("SEC-1", "modules/network/main.tf", None, '\n# password = "not-a-placeholder"\n'),
]


@pytest.mark.parametrize(
    ("rule", "file", "old", "new"),
    MUTATIONS,
    ids=[f"{rule}-{n}" for n, (rule, *_rest) in enumerate(MUTATIONS)],
)
def test_each_rule_fires_on_a_broken_copy(
    tmp_path: Path, rule: str, file: str, old: str | None, new: str
) -> None:
    report = _mutated(tmp_path, file, old, new)
    fired = {f.rule for f in report.errors}
    assert rule in fired, render(report)
    assert "PARSE" not in fired
    assert not report.ok


def test_every_rule_is_shown_to_fire() -> None:
    covered = {m[0] for m in MUTATIONS} | {"REF-5", "PLAN-1"}  # both have their own tests
    assert covered == set(RULES)


def test_an_unused_variable_is_only_a_warning(tmp_path: Path) -> None:
    extra = '\nvariable "unused_thing" {\n  type    = string\n  default = ""\n}\n'
    report = _mutated(tmp_path, "modules/network/variables.tf", None, extra)
    assert report.ok
    assert [(f.rule, f.severity) for f in report.findings] == [("REF-5", WARNING)]


def test_a_file_that_does_not_parse_fails_the_check(tmp_path: Path) -> None:
    report = _mutated(tmp_path, "modules/keys/main.tf", None, '\nlocals {\n  x = "open\n}\n')
    assert not report.ok
    assert [f.rule for f in report.findings] == ["PARSE"]
    assert "infra/terraform/modules/keys/main.tf:" in report.findings[0].where
    assert "newline in a string" in report.findings[0].message


def test_plan_rules_and_summary(tmp_path: Path) -> None:
    plan = {
        "resource_changes": [
            {
                "address": "module.service.aws_lb.this",
                "type": "aws_lb",
                "change": {"actions": ["create"], "after": {"internal": False}},
            },
            {
                "address": "module.database[0].aws_db_instance.this",
                "type": "aws_db_instance",
                "change": {"actions": ["create"], "after": {"publicly_accessible": False}},
            },
        ]
    }
    summary, findings = check_plan(plan)
    assert summary["resources"] == 2 and summary["actions"] == {"create": 2}
    assert [(f.rule, f.where) for f in findings] == [("PLAN-1", "module.service.aws_lb.this")]
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan))
    report = run(TF, path)
    assert not report.ok and {f.rule for f in report.errors} == {"PLAN-1"}
    assert report.plan == summary


def test_cli_infra_check_prints_and_writes_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "iac" / "report.json"
    assert main(["infra", "check", "--json", str(out)]) == 0
    data = json.loads(out.read_text())
    assert data["ok"] is True and data["errors"] == 0 and set(data["rules"]) == set(RULES)
    assert f"PASS: 0 errors, 0 warnings; {len(RULES)}/{len(RULES)}" in capsys.readouterr().out


def test_cli_worker_is_refused_until_the_shared_store_exists(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["worker"]) == 2
    err = capsys.readouterr().err
    assert "R-ENG-1" in err and "R-ENG-2" in err and "axiom serve" in err
