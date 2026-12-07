"""The GitHub workflows keep the release and deploy controls docs/CLOUD.md describes.

The actions are pinned to the commits their release tags pointed to on 2026-12-07 (looked up with
`git ls-remote`); the comment beside each pin names the tag. Nothing here runs a workflow.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from axiom.paths import repo_root

WORKFLOWS = repo_root() / ".github" / "workflows"
PINNED = {
    "actions/checkout": ("3d3c42e5aac5ba805825da76410c181273ba90b1", "v7.0.1"),
    "actions/download-artifact": ("9000827ccba6bdab643e8b6fd33ac0654aef8333", "v8.0.2"),
    "actions/upload-artifact": ("cf430e030ddbb5b0abf93d22962f4752f3646cd9", "v7.0.2"),
    "astral-sh/setup-uv": ("36300bab3f61b84e19f32b6bd26b7897f3c7e951", "v10.4.2"),
    "aws-actions/amazon-ecr-login": ("7290e214a610b32bc0eef81748948b6d466a8783", "v2.2.0"),
    "aws-actions/configure-aws-credentials": (
        "dc15517bef6b1d2dbba9c6871a971c61ecfbc08e",
        "v6.3.2",
    ),
    "docker/build-push-action": ("c3c9e263c25d99ce0380d002d59b67737d91b0dc", "v7.4.0"),
    "docker/setup-buildx-action": ("f87e5991a6d7451dcb8d9637bfbc97413f497069", "v4.4.1"),
    "hashicorp/setup-terraform": ("dfe3c3f87815947d99a8997f908cb6525fc44e9e", "v4.0.1"),
    "sigstore/cosign-installer": ("881c63bd87e38389154debd8331404ce7ca8a3ab", "v4.1.4"),
}


def _load(name: str) -> dict[Any, Any]:
    data = yaml.safe_load((WORKFLOWS / name).read_text())
    assert isinstance(data, dict)
    return data


def _triggers(workflow: dict[Any, Any]) -> set[str]:
    on = workflow.get("on", workflow.get(True))  # YAML 1.1 reads a bare `on` key as True
    return set(on) if isinstance(on, dict) else {on} if isinstance(on, str) else set(on or [])


def _steps(workflow: dict[Any, Any]) -> list[dict[str, Any]]:
    return [step for job in workflow["jobs"].values() for step in job["steps"]]


@pytest.mark.parametrize("name", ["ci.yml", "release.yml", "deploy.yml"])
def test_every_action_is_pinned_to_a_reviewed_commit(name: str) -> None:
    text = (WORKFLOWS / name).read_text()
    uses = re.findall(r"uses:\s*([\w./-]+)@(\S+)(?:\s*#\s*(\S+))?", text)
    assert uses
    for action, ref, tag in uses:
        assert action in PINNED, f"{action} is not in the reviewed list"
        assert (ref, tag) == PINNED[action], f"{action}@{ref} # {tag}"


@pytest.mark.parametrize("name", ["ci.yml", "release.yml", "deploy.yml"])
def test_checkouts_do_not_keep_the_token(name: str) -> None:
    for step in _steps(_load(name)):
        if str(step.get("uses", "")).startswith("actions/checkout@"):
            assert step["with"]["persist-credentials"] is False


def test_ci_runs_on_pull_requests_and_never_holds_cloud_credentials() -> None:
    ci = _load("ci.yml")
    assert _triggers(ci) == {"pull_request", "workflow_dispatch"}
    assert ci["permissions"] == {"contents": "read"}
    assert "configure-aws-credentials" not in (WORKFLOWS / "ci.yml").read_text()


def test_release_is_manual_from_main_without_an_environment() -> None:
    release = _load("release.yml")
    assert _triggers(release) == {"workflow_dispatch"}
    assert release["permissions"] == {"contents": "read", "id-token": "write"}
    job = release["jobs"]["release"]
    assert job["if"] == "github.ref == 'refs/heads/main'"
    # The release role trusts `ref:refs/heads/main`; an environment would change the token subject.
    assert "environment" not in job
    text = (WORKFLOWS / "release.yml").read_text()
    assert "--tlog-upload=false" in text and "cosign-release: v2.6.6" in text
    assert "steps.build.outputs.digest" in text


def test_deploy_is_manual_and_applies_only_after_the_protected_environment() -> None:
    deploy = _load("deploy.yml")
    assert _triggers(deploy) == {"workflow_dispatch"}
    plan, apply = deploy["jobs"]["plan"], deploy["jobs"]["apply"]
    assert "environment" not in plan  # read-only plan role, any reviewer-free run
    assert apply["needs"] == "plan"
    assert "aws-production" in apply["environment"] and "aws-staging" in apply["environment"]
    run = "\n".join(str(s.get("run", "")) for s in apply["steps"])
    assert "terraform apply tfplan" in run and "-auto-approve" not in run
    plan_run = "\n".join(str(s.get("run", "")) for s in plan["steps"])
    assert "-lock=false" in plan_run and "axiom infra check --plan" in plan_run
    assert "cosign verify --key infra/keys/image-signing.pub" in plan_run


def test_terraform_and_cosign_versions_match_the_docs() -> None:
    text = "".join((WORKFLOWS / n).read_text() for n in ("ci.yml", "deploy.yml"))
    assert set(re.findall(r'terraform_version: "([\d.]+)"', text)) == {"1.17.3"}
    versions = (repo_root() / "infra" / "terraform" / "stack" / "versions.tf").read_text()
    assert 'version = "6.75.0"' in versions


def test_workflow_files_are_the_three_reviewed_ones() -> None:
    assert sorted(p.name for p in WORKFLOWS.glob("*.y*ml")) == [
        "ci.yml",
        "deploy.yml",
        "release.yml",
    ]


def test_paths_the_workflows_name_exist() -> None:
    root = repo_root()
    for path in ("scripts/verify.sh", "infra/scripts/lint.sh", "infra/terraform/stack"):
        assert (root / path).exists(), path
    for env in ("staging", "production"):
        assert (root / "infra" / "terraform" / "envs" / env / "backend.hcl").exists()
        assert Path(root / "infra" / "terraform" / "envs" / env / "terraform.tfvars").exists()
