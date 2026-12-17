"""Phase 0 self-verification tests for GeoHarvest AI workspace guardrails and package layout."""

from __future__ import annotations

import importlib
import re
import tomllib
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
ALLOWED_RULE_TRIGGERS = frozenset({"always_on", "model_decision", "glob", "manual"})
EXPECTED_RULE_FILES = frozenset(
    {
        "anti-leakage.md",
        "hardware-vram.md",
        "contracts-and-pods.md",
    }
)
REQUIRED_SUBPACKAGES = (
    "geoharvest_ai",
    "geoharvest_ai.contracts",
    "geoharvest_ai.data",
    "geoharvest_ai.neurons",
    "geoharvest_ai.knowledge",
    "geoharvest_ai.causal",
    "geoharvest_ai.experts",
    "geoharvest_ai.hindcast",
    "geoharvest_ai.meta",
    "geoharvest_ai.evaluation",
    "geoharvest_ai.atlas",
)
BANNED_PHASE1_TO_5_DEPS = ("neo4j", "pymilvus")
_FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|\Z)", re.DOTALL)


def _parse_yaml_frontmatter(path: Path) -> dict[str, object]:
    """Extract and parse leading YAML frontmatter from a Markdown file."""
    content = path.read_text(encoding="utf-8")
    match = _FRONTMATTER_RE.match(content)
    assert match is not None, f"{path.relative_to(REPO_ROOT)} must begin with YAML frontmatter"
    parsed = yaml.safe_load(match.group(1))
    assert isinstance(parsed, dict), (
        f"{path.relative_to(REPO_ROOT)} YAML frontmatter must deserialize to a mapping"
    )
    return parsed


@pytest.mark.unit
def test_root_agents_md_exists_and_contains_core_invariants() -> None:
    """Verify root AGENTS.md exists and documents mandatory GeoHarvest AI invariants."""
    agents_md = REPO_ROOT / "AGENTS.md"
    assert agents_md.is_file(), "Root AGENTS.md is missing"

    text = agents_md.read_text(encoding="utf-8")
    for required_token in ("8 GB VRAM", "Isolation Forest", "temporal", "Pydantic"):
        assert required_token in text, (
            f"AGENTS.md is missing required invariant token: {required_token!r}"
        )


@pytest.mark.unit
def test_antigravity_rules_are_flat_with_valid_frontmatter() -> None:
    """Verify .agents/rules/ contains only flat .md files with valid snake_case trigger metadata."""
    rules_dir = REPO_ROOT / ".agents" / "rules"
    assert rules_dir.is_dir(), ".agents/rules/ directory is missing"

    entries = sorted(rules_dir.iterdir())
    assert entries, ".agents/rules/ must not be empty"

    subdirs = [entry for entry in entries if entry.is_dir()]
    assert not subdirs, f".agents/rules/ must be flat (found subdirectories: {subdirs})"

    non_markdown = [entry for entry in entries if not entry.is_file() or entry.suffix != ".md"]
    assert not non_markdown, f".agents/rules/ must contain only .md files (found: {non_markdown})"

    actual_names = {entry.name for entry in entries}
    missing = EXPECTED_RULE_FILES - actual_names
    assert not missing, f"Missing expected rule files in .agents/rules/: {sorted(missing)}"

    for rule_file in entries:
        frontmatter = _parse_yaml_frontmatter(rule_file)
        trigger = frontmatter.get("trigger")
        assert isinstance(trigger, str) and trigger in ALLOWED_RULE_TRIGGERS, (
            f"{rule_file.name} has invalid trigger {trigger!r}; "
            f"expected one of {sorted(ALLOWED_RULE_TRIGGERS)}"
        )
        if trigger == "glob":
            globs = frontmatter.get("globs")
            assert isinstance(globs, str) and globs.strip(), (
                f"{rule_file.name} has trigger='glob' and must specify a non-empty 'globs' field"
            )


@pytest.mark.unit
def test_phase_gate_verify_skill_has_valid_frontmatter() -> None:
    """Verify .agents/skills/phase-gate-verify/SKILL.md exists with valid name and description."""
    skill_path = REPO_ROOT / ".agents" / "skills" / "phase-gate-verify" / "SKILL.md"
    assert skill_path.is_file(), "phase-gate-verify SKILL.md is missing"

    frontmatter = _parse_yaml_frontmatter(skill_path)
    name = frontmatter.get("name")
    description = frontmatter.get("description")

    assert name == "phase-gate-verify", f"Expected skill name 'phase-gate-verify', got {name!r}"
    assert isinstance(description, str) and description.strip(), (
        "phase-gate-verify SKILL.md must define a non-empty 'description'"
    )


@pytest.mark.unit
@pytest.mark.parametrize("module_name", REQUIRED_SUBPACKAGES)
def test_geoharvest_ai_subpackages_are_importable(module_name: str) -> None:
    """Verify every Phase 0 geoharvest_ai subpackage imports cleanly."""
    module = importlib.import_module(module_name)
    assert module is not None


@pytest.mark.unit
def test_no_banned_phase1_to_5_dependencies_in_pyproject() -> None:
    """Verify banned Phase 1-5 dependencies (neo4j, pymilvus) do not appear in pyproject.toml."""
    pyproject_path = REPO_ROOT / "pyproject.toml"
    assert pyproject_path.is_file(), "pyproject.toml is missing"

    raw_text = pyproject_path.read_text(encoding="utf-8")
    parsed = tomllib.loads(raw_text)

    declared_deps: list[str] = list(parsed.get("project", {}).get("dependencies", []))
    for extra_deps in parsed.get("project", {}).get("optional-dependencies", {}).values():
        declared_deps.extend(extra_deps)

    for banned in BANNED_PHASE1_TO_5_DEPS:
        pattern = re.compile(rf"\b{re.escape(banned)}\b", re.IGNORECASE)
        assert not any(pattern.search(dep) for dep in declared_deps), (
            f"Banned Phase 1-5 dependency {banned!r} found in pyproject.toml dependencies"
        )
        assert pattern.search(raw_text) is None, (
            f"Banned Phase 1-5 dependency token {banned!r} appears in pyproject.toml"
        )


@pytest.mark.unit
def test_phase0_architecture_docs_and_workspace_placeholders_exist() -> None:
    """Verify Phase 0 architecture documentation and directory placeholders exist."""
    arch_doc = REPO_ROOT / "docs" / "ARCHITECTURE_DECISIONS.md"
    assert arch_doc.is_file(), "docs/ARCHITECTURE_DECISIONS.md is missing"
    arch_text = arch_doc.read_text(encoding="utf-8")
    for exp_id in (f"E{idx:02d}" for idx in range(1, 10)):
        assert exp_id in arch_text, (
            f"docs/ARCHITECTURE_DECISIONS.md is missing ablation benchmark {exp_id}"
        )

    for placeholder in ("configs/.gitkeep", "artifacts/.gitkeep", "deploy/.gitkeep"):
        assert (REPO_ROOT / placeholder).is_file(), f"Missing workspace placeholder: {placeholder}"
