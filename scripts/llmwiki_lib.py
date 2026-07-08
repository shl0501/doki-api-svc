from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import date
from pathlib import Path

SUPPORTED_TYPES = {
    "decision",
    "architecture",
    "domain",
    "runbook",
    "glossary",
    "onboarding",
    "index",
    "contract",
    "flow",
    "raw",
    "log",
}
VALID_STATUSES = {"draft", "current", "superseded", "deprecated", "archived"}
RAW_EVENT_TYPES = {
    "intent",
    "decision",
    "evidence",
    "conflict",
    "root_cause",
    "review_constraint",
    "maintenance",
}
RAW_SENSITIVITY_LEVELS = {"normal", "sensitive", "secret-redacted"}
RAW_SYNTHESIS_STATUSES = {"pending", "ingested", "blocked"}
MAINTAIN_CATEGORIES = (
    "raw_pending",
    "raw_blocked",
    "raw_orphaned_ingestion",
    "wiki_stale",
    "wiki_review_due",
    "wiki_draft_aging",
    "wiki_contradiction",
    "catalog_drift",
    "archive_candidates",
    "missing_root",
)
CONTRADICTION_MARKER = "⚠️ Contradiction:"
PLACEHOLDER_PATTERN = re.compile(r"\b(TODO|TBD|PLACEHOLDER)\b", re.IGNORECASE)
MARKDOWN_LINK_PATTERN = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]+)\)")
SECRET_PATTERN = re.compile(
    r"(BEGIN (RSA |DSA |EC |OPENSSH )?PRIVATE KEY|sk-[A-Za-z0-9_-]{20,}|api[_-]?key\s*=\s*[^\s]+)",
    re.IGNORECASE,
)
HANGUL_PATTERN = re.compile(r"[가-힣]")
LATIN_WORD_PATTERN = re.compile(r"\b[A-Za-z][A-Za-z'-]*\b")
PUBLISH_ASSET_SUFFIXES = {".avif", ".gif", ".jpeg", ".jpg", ".png", ".svg", ".webp"}


@dataclass(frozen=True)
class ValidationResult:
    errors: list[str]
    warnings: list[str]

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass(frozen=True)
class MaintainItem:
    category: str
    path: str
    message: str
    detail: str = ""

    def to_json_data(self) -> dict[str, str]:
        return {
            "category": self.category,
            "path": self.path,
            "message": self.message,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class MaintainReport:
    items: list[MaintainItem]

    def by_category(self, category: str) -> list[MaintainItem]:
        return [item for item in self.items if item.category == category]

    def to_json_data(self) -> dict[str, object]:
        counts = {category: 0 for category in MAINTAIN_CATEGORIES}
        for item in self.items:
            counts[item.category] = counts.get(item.category, 0) + 1
        return {
            "items": [item.to_json_data() for item in self.items],
            "counts": counts,
        }


def sync_agent_skills(root: Path, *, check: bool) -> int:
    root = root.resolve()
    source_root = root / "agent-skills"
    targets = [root / ".agents" / "skills", root / ".claude" / "skills"]
    errors: list[str] = []

    if not source_root.exists():
        print(f"Missing skill source directory: {source_root.relative_to(root)}")
        return 1

    for source_file in sorted(source_root.glob("*/SKILL.md")):
        relative = source_file.relative_to(source_root)
        source_text = source_file.read_text(encoding="utf-8")
        for target_root in targets:
            target_file = target_root / relative
            if check:
                if not target_file.exists():
                    errors.append(f"Missing skill copy: {target_file.relative_to(root)}")
                elif target_file.read_text(encoding="utf-8") != source_text:
                    errors.append(f"Skill copy mismatch: {target_file.relative_to(root)}")
            else:
                target_file.parent.mkdir(parents=True, exist_ok=True)
                target_file.write_text(source_text, encoding="utf-8")

    if errors:
        for error in errors:
            print(error)
        return 1

    if check:
        print("Skill copies are synchronized.")
    else:
        print("Skill copies synchronized.")
    return 0


def validate(root: Path, *, changed_only: bool = False, base: str | None = None) -> int:
    result = validate_root(root.resolve(), changed_only=changed_only, base=base)
    for warning in result.warnings:
        print(f"WARNING: {warning}")
    for error in result.errors:
        print(f"ERROR: {error}")
    if result.ok:
        print("LLMWiki validation passed.")
        return 0
    print("LLMWiki validation failed.")
    return 1


def validate_root(
    root: Path,
    *,
    changed_only: bool = False,
    base: str | None = None,
) -> ValidationResult:
    errors: list[str] = []
    warnings: list[str] = []
    llmwiki_root = root / "llmwiki"
    if not llmwiki_root.exists():
        errors.append("missing llmwiki directory")
        return ValidationResult(errors=errors, warnings=warnings)

    for required_path in ("llmwiki/llm-entry.md", "llmwiki/log.md"):
        if not (root / required_path).exists():
            errors.append(f"missing required LLMWiki maintenance document: {required_path}")

    seen_ids: dict[str, Path] = {}
    for path in sorted(llmwiki_root.rglob("*.md")):
        relative = path.relative_to(root).as_posix()
        if "/templates/" in f"/{relative}":
            continue
        frontmatter = _frontmatter(path, errors)
        if frontmatter is None:
            continue
        _validate_frontmatter(path, root, frontmatter, seen_ids, errors, warnings)
        _validate_markdown_links(path, root, errors)
        _validate_placeholders(path, root, errors)
        _validate_user_facing_body_language(path, root, errors)
        _validate_secret_patterns(path, root, warnings)
        if frontmatter.get("type") == "raw":
            _validate_raw_secret_patterns(path, root, errors)

    legacy_api_wiki_root = root / "docs" / "llm-wiki"
    if legacy_api_wiki_root.exists():
        for path in sorted(legacy_api_wiki_root.rglob("*.md")):
            _validate_user_facing_body_language(path, root, errors)

    _validate_isolated_documents(llmwiki_root, root, warnings)
    _validate_raw_catalog(llmwiki_root, root, errors)
    _validate_skill_sync(root, errors)
    _validate_pr_template(root, errors)
    if changed_only:
        _validate_changed_maintenance_log(root, base=base, warnings=warnings)
    return ValidationResult(errors=errors, warnings=warnings)


def stale(root: Path) -> int:
    result = validate_root(root.resolve())
    for warning in result.warnings:
        print(f"WARNING: {warning}")
    if not result.warnings:
        print("No LLMWiki stale warnings.")
    return 0


def impact(root: Path, *, base: str | None, head: str | None) -> int:
    root = root.resolve()
    base_ref = base or "HEAD~1"
    head_ref = head or "HEAD"

    try:
        result = subprocess.run(
            ["git", "diff", "--name-only", f"{base_ref}...{head_ref}"],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        )
        changed_files = {
            normalized
            for line in result.stdout.strip().splitlines()
            if (normalized := _normalize_repo_path(line))
        }
    except subprocess.CalledProcessError as e:
        print(f"ERROR: git diff failed: {e.stderr.strip()}")
        return 1

    if not changed_files:
        print("변경된 파일 없음 — LLMWiki 영향 없음.")
        return 0

    llmwiki_root = root / "llmwiki"
    affected: list[tuple[str, list[str]]] = []
    errors: list[str] = []

    for path in sorted(llmwiki_root.rglob("*.md")):
        relative = path.relative_to(root).as_posix()
        if "/templates/" in f"/{relative}":
            continue
        frontmatter = _frontmatter(path, errors)
        if not frontmatter or frontmatter.get("type") == "index":
            continue

        doc_refs: set[str] = set()

        applies_to = frontmatter.get("applies_to") or []
        if isinstance(applies_to, list):
            doc_refs.update(
                normalized
                for ref in applies_to
                if isinstance(ref, str) and (normalized := _normalize_repo_path(ref))
            )

        source_refs = frontmatter.get("source_refs") or []
        if isinstance(source_refs, list):
            for ref in source_refs:
                if isinstance(ref, dict) and ref.get("kind") in {"code", "test"}:
                    p = ref.get("path")
                    if isinstance(p, str) and (normalized := _normalize_repo_path(p)):
                        doc_refs.add(normalized)

        matched = sorted(
            changed_file
            for changed_file in changed_files
            if any(_path_ref_matches(ref, changed_file) for ref in doc_refs)
        )
        if matched:
            affected.append((relative, matched))

    if not affected:
        print("LLMWiki 영향 없음 — 변경된 파일을 참조하는 wiki 문서 없음.")
        return 0

    lines = [
        f"LLMWIKI_AFFECTED: {len(affected)}개 문서가 이 PR의 변경 파일을 참조합니다.",
        "",
        "| Wiki 문서 | 변경된 참조 파일 |",
        "|---|---|",
    ]
    for doc, files in affected:
        files_cell = ", ".join(f"`{f}`" for f in files)
        lines.append(f"| `{doc}` | {files_cell} |")
    lines.append("")
    lines.append("내용이 여전히 정확한지 확인 후 필요하면 갱신해 주세요.")

    print("\n".join(lines))
    return 0


def _normalize_repo_path(path: str) -> str | None:
    normalized = path.strip().replace("\\", "/")
    if not normalized:
        return None
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:/", normalized):
        return None
    while normalized.startswith("./"):
        normalized = normalized[2:]
    normalized = normalized.strip("/")
    if not normalized or normalized == ".":
        return None
    return normalized


def _path_ref_matches(ref: str, changed_file: str) -> bool:
    return changed_file == ref or changed_file.startswith(f"{ref}/")


def _changed_files(root: Path, *, base: str | None) -> set[str]:
    base_ref = base or "HEAD~1"
    commands = [
        ["git", "diff", "--name-only", f"{base_ref}...HEAD"],
        ["git", "diff", "--name-only", base_ref],
        ["git", "ls-files", "--others", "--exclude-standard"],
    ]
    changed: set[str] = set()
    for command in commands:
        result = subprocess.run(
            command,
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            continue
        changed.update(
            normalized
            for line in result.stdout.strip().splitlines()
            if (normalized := _normalize_repo_path(line))
        )
    return changed


def _validate_changed_maintenance_log(root: Path, *, base: str | None, warnings: list[str]) -> None:
    changed = _changed_files(root, base=base)
    if not changed:
        return
    requires_log = any(
        path.startswith("llmwiki/")
        or path.startswith("agent-skills/")
        or path.startswith(".agents/skills/")
        or path.startswith(".claude/skills/")
        or path == ".github/pull_request_template.md"
        or path == ".github/PULL_REQUEST_TEMPLATE.md"
        or path == ".github/workflows/llmwiki-validate.yml"
        for path in changed
    )
    log_changed = "llmwiki/log.md" in changed
    if requires_log and not log_changed:
        warnings.append("LLMWiki-related files changed without llmwiki/log.md update")


def maintain_report(root: Path, *, include_archive_candidates: bool = False) -> MaintainReport:
    root = root.resolve()
    errors: list[str] = []
    items: list[MaintainItem] = []
    llmwiki_root = root / "llmwiki"
    if not llmwiki_root.exists():
        return MaintainReport(items=[MaintainItem("missing_root", "llmwiki", "missing llmwiki directory")])

    frontmatters = _collect_llmwiki_frontmatters(llmwiki_root, root, errors)
    items.extend(_collect_raw_backlog_items(root, frontmatters))
    items.extend(_collect_raw_provenance_items(root, frontmatters))
    items.extend(_collect_wiki_health_items(root, frontmatters))
    items.extend(_collect_wiki_stale_items(root, frontmatters))
    items.extend(_collect_wiki_contradiction_items(root, frontmatters))
    items.extend(_collect_catalog_drift_items(root, frontmatters))
    if include_archive_candidates:
        items.extend(_collect_archive_candidate_items(root, frontmatters))
    return MaintainReport(items=items)


def maintain(
    root: Path,
    *,
    as_json: bool = False,
    fix_catalog: bool = False,
    include_archive_candidates: bool = False,
) -> int:
    root = root.resolve()
    if fix_catalog:
        _fix_raw_catalog(root)
    report = maintain_report(root, include_archive_candidates=include_archive_candidates)
    if as_json:
        print(json.dumps(report.to_json_data(), ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    if not report.items:
        print("LLMWiki maintenance report: no findings.")
        return 0
    print("LLMWiki maintenance report:")
    current_category = None
    for item in sorted(report.items, key=lambda entry: (entry.category, entry.path, entry.detail)):
        if item.category != current_category:
            current_category = item.category
            print("")
            print(f"## {item.category}")
        detail = f" - {item.detail}" if item.detail else ""
        print(f"- {item.path}: {item.message}{detail}")
    return 0


def _collect_llmwiki_frontmatters(
    llmwiki_root: Path,
    root: Path,
    errors: list[str],
) -> dict[Path, dict[str, object]]:
    frontmatters: dict[Path, dict[str, object]] = {}
    for path in sorted(llmwiki_root.rglob("*.md")):
        relative = path.relative_to(root).as_posix()
        if "/templates/" in f"/{relative}":
            continue
        frontmatter = _frontmatter(path, errors)
        if frontmatter is not None:
            frontmatters[path] = frontmatter
    return frontmatters


def _collect_raw_backlog_items(
    root: Path,
    frontmatters: dict[Path, dict[str, object]],
) -> list[MaintainItem]:
    items: list[MaintainItem] = []
    for path, frontmatter in sorted(frontmatters.items(), key=lambda pair: pair[0].as_posix()):
        if frontmatter.get("type") != "raw":
            continue
        relative = path.relative_to(root).as_posix()
        status = frontmatter.get("synthesis_status")
        title = str(frontmatter.get("title") or path.stem)
        if status == "pending":
            items.append(MaintainItem("raw_pending", relative, "raw document is pending synthesis", title))
        elif status == "blocked":
            items.append(MaintainItem("raw_blocked", relative, "raw document is blocked", title))
    return items


def _collect_raw_provenance_items(
    root: Path,
    frontmatters: dict[Path, dict[str, object]],
) -> list[MaintainItem]:
    items: list[MaintainItem] = []
    for raw_path, raw_frontmatter in sorted(frontmatters.items(), key=lambda pair: pair[0].as_posix()):
        if raw_frontmatter.get("type") != "raw" or raw_frontmatter.get("synthesis_status") != "ingested":
            continue
        raw_relative = raw_path.relative_to(root).as_posix()
        ingested_into = raw_frontmatter.get("ingested_into")
        if not isinstance(ingested_into, list):
            continue
        for target_ref in ingested_into:
            if not isinstance(target_ref, str):
                continue
            target_path = (raw_path.parent / target_ref).resolve()
            target_frontmatter = frontmatters.get(target_path)
            if target_frontmatter is None:
                continue
            source_refs = target_frontmatter.get("source_refs")
            if not _source_refs_include_raw(source_refs, raw_relative):
                items.append(
                    MaintainItem(
                        "raw_orphaned_ingestion",
                        raw_relative,
                        "ingested raw target does not cite raw source_refs",
                        target_path.relative_to(root).as_posix(),
                    )
                )
    return items


def _source_refs_include_raw(source_refs: object, raw_relative: str) -> bool:
    if not isinstance(source_refs, list):
        return False
    for source_ref in source_refs:
        if not isinstance(source_ref, dict):
            continue
        if source_ref.get("kind") == "raw" and source_ref.get("path") == raw_relative:
            return True
    return False


def _collect_wiki_health_items(
    root: Path,
    frontmatters: dict[Path, dict[str, object]],
) -> list[MaintainItem]:
    items: list[MaintainItem] = []
    today = date.today()
    for path, frontmatter in sorted(frontmatters.items(), key=lambda pair: pair[0].as_posix()):
        if frontmatter.get("type") == "raw":
            continue
        relative = path.relative_to(root).as_posix()
        review_after = frontmatter.get("review_after")
        if isinstance(review_after, str):
            try:
                parsed = date.fromisoformat(review_after)
            except ValueError:
                parsed = None
            if parsed is not None and parsed < today:
                items.append(MaintainItem("wiki_review_due", relative, "review_after has passed", review_after))
        if frontmatter.get("status") == "draft":
            created_at = frontmatter.get("created_at")
            if isinstance(created_at, str):
                try:
                    created = date.fromisoformat(created_at)
                except ValueError:
                    created = None
                if created is not None and (today - created).days > 30:
                    items.append(MaintainItem("wiki_draft_aging", relative, "draft document is older than 30 days", created_at))
    return items


def _collect_wiki_stale_items(
    root: Path,
    frontmatters: dict[Path, dict[str, object]],
) -> list[MaintainItem]:
    items: list[MaintainItem] = []
    for path, frontmatter in sorted(frontmatters.items(), key=lambda pair: pair[0].as_posix()):
        if frontmatter.get("type") == "raw":
            continue
        source_refs = frontmatter.get("source_refs")
        if not isinstance(source_refs, list):
            continue
        doc_mtime = path.stat().st_mtime
        relative = path.relative_to(root).as_posix()
        for source_ref in source_refs:
            if not isinstance(source_ref, dict):
                continue
            if source_ref.get("kind") not in {"code", "test"}:
                continue
            ref_path = source_ref.get("path")
            if not isinstance(ref_path, str):
                continue
            source_path = (root / ref_path)
            if not source_path.exists():
                continue
            if source_path.stat().st_mtime > doc_mtime:
                items.append(
                    MaintainItem(
                        "wiki_stale",
                        relative,
                        "source path is newer than document",
                        ref_path,
                    )
                )
    return items


def _collect_wiki_contradiction_items(
    root: Path,
    frontmatters: dict[Path, dict[str, object]],
) -> list[MaintainItem]:
    items: list[MaintainItem] = []
    for path, frontmatter in sorted(frontmatters.items(), key=lambda pair: pair[0].as_posix()):
        if frontmatter.get("type") == "raw":
            continue
        relative = path.relative_to(root).as_posix()
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if CONTRADICTION_MARKER not in line:
                continue
            if not line.lstrip().startswith(">"):
                # blockquote 형식(`> ⚠️ Contradiction:`)만 실제 모순 블록이다. 규약 설명 등 본문 언급은 제외한다.
                continue
            snippet = line.strip().replace(CONTRADICTION_MARKER, "Contradiction:")
            if len(snippet) > 80:
                snippet = snippet[:77] + "..."
            items.append(
                MaintainItem(
                    "wiki_contradiction",
                    relative,
                    "unresolved contradiction marker",
                    f"line {line_number}: {snippet}",
                )
            )
    return items


def _collect_catalog_drift_items(
    root: Path,
    frontmatters: dict[Path, dict[str, object]],
) -> list[MaintainItem]:
    raw_root = root / "llmwiki" / "raw"
    raw_index = raw_root / "index.md"
    linked_targets: set[Path] = set()
    if raw_index.exists():
        for match in MARKDOWN_LINK_PATTERN.finditer(_body(raw_index.read_text(encoding="utf-8"))):
            target = match.group(1).split("#", 1)[0]
            if not target or _is_external_link(target):
                continue
            linked_targets.add((raw_index.parent / target).resolve())

    items: list[MaintainItem] = []
    for raw_path, frontmatter in sorted(frontmatters.items(), key=lambda pair: pair[0].as_posix()):
        if frontmatter.get("type") != "raw" or raw_path.name == "index.md":
            continue
        if raw_path.parent.resolve() != raw_root.resolve():
            continue
        if raw_path.resolve() not in linked_targets:
            items.append(
                MaintainItem(
                    "catalog_drift",
                    raw_path.relative_to(root).as_posix(),
                    "raw document is missing from llmwiki/raw/index.md",
                    str(frontmatter.get("title") or raw_path.stem),
                )
            )
    return items


def _collect_archive_candidate_items(
    root: Path,
    frontmatters: dict[Path, dict[str, object]],
) -> list[MaintainItem]:
    items: list[MaintainItem] = []
    today = date.today()
    for raw_path, frontmatter in sorted(frontmatters.items(), key=lambda pair: pair[0].as_posix()):
        if frontmatter.get("type") != "raw" or frontmatter.get("synthesis_status") != "ingested":
            continue
        if raw_path.parent.resolve() != (root / "llmwiki" / "raw").resolve():
            continue
        updated_at = frontmatter.get("updated_at")
        if not isinstance(updated_at, str):
            continue
        try:
            parsed = date.fromisoformat(updated_at)
        except ValueError:
            continue
        if (today - parsed).days > 30:
            items.append(
                MaintainItem(
                    "archive_candidates",
                    raw_path.relative_to(root).as_posix(),
                    "ingested raw is older than 30 days",
                    updated_at,
                )
            )
    return items


def _fix_raw_catalog(root: Path) -> None:
    raw_root = root / "llmwiki" / "raw"
    raw_root.mkdir(parents=True, exist_ok=True)
    raw_index = raw_root / "index.md"
    errors: list[str] = []
    frontmatters: dict[Path, dict[str, object]] = {}
    for raw_path in sorted(raw_root.glob("*.md")):
        if raw_path.name == "index.md":
            continue
        frontmatter = _frontmatter(raw_path, errors)
        if frontmatter is not None and frontmatter.get("type") == "raw":
            frontmatters[raw_path] = frontmatter

    original = raw_index.read_text(encoding="utf-8") if raw_index.exists() else ""
    existing_descriptions = _read_raw_catalog_descriptions(original) if original else {}
    rows = _render_raw_catalog_rows(frontmatters, existing_descriptions=existing_descriptions)
    if original:
        catalog = _replace_raw_catalog_sources_table(original, rows)
    else:
        catalog = _default_raw_catalog(rows)
    raw_index.write_text(catalog, encoding="utf-8")


def _read_raw_catalog_descriptions(original: str) -> dict[str, str]:
    descriptions: dict[str, str] = {}
    in_sources = False
    saw_row = False
    for line in original.splitlines():
        stripped = line.strip()
        if stripped == "## Sources":
            in_sources = True
            continue
        if not in_sources:
            continue
        if not stripped.startswith("|"):
            if saw_row:
                break
            continue
        saw_row = True
        cells = _split_markdown_table_cells(stripped)
        if len(cells) < 2:
            continue
        link_match = re.match(r"^\[([^\]]+)\]\(([^)]+)\)$", cells[0])
        if not link_match:
            continue
        descriptions[link_match.group(2)] = cells[1]
    return descriptions


def _split_markdown_table_cells(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]

    cells: list[str] = []
    current: list[str] = []
    escape = False
    for char in stripped:
        if escape:
            current.append(char)
            escape = False
            continue
        if char == "\\":
            current.append(char)
            escape = True
            continue
        if char == "|":
            cells.append("".join(current).strip())
            current = []
            continue
        current.append(char)
    cells.append("".join(current).strip())
    return cells


def _render_raw_catalog_rows(
    frontmatters: dict[Path, dict[str, object]],
    *,
    existing_descriptions: dict[str, str] | None = None,
) -> list[str]:
    rows: list[str] = []
    for raw_path, frontmatter in sorted(
        frontmatters.items(),
        key=lambda pair: (str(pair[1].get("synthesis_status") or ""), pair[0].name),
    ):
        title = str(frontmatter.get("title") or raw_path.stem)
        description = None
        if existing_descriptions is not None:
            description = existing_descriptions.get(raw_path.name)
        if not description:
            synthesis_status = str(frontmatter.get("synthesis_status") or "unknown")
            description = f"이 raw 문서는 `{synthesis_status}` 상태다."
        rows.append(f"| [{title}]({raw_path.name}) | {description} |")
    return rows


def _replace_raw_catalog_sources_table(original: str, rows: list[str]) -> str:
    header = "| Source | 설명 |\n|---|---|"
    replacement = header
    if rows:
        replacement += "\n" + "\n".join(rows)
    table_start = original.find(header)
    if table_start < 0:
        addition = "\n\n## Sources\n\n" + replacement + "\n"
        if original.endswith("\n"):
            return original.rstrip("\n") + addition
        return original + addition

    before = original[:table_start]
    after = original[table_start + len(header) :]
    if after.startswith("\n"):
        after = after[1:]
    after_lines = after.splitlines(keepends=True)
    index = 0
    while index < len(after_lines) and after_lines[index].startswith("|"):
        index += 1
    suffix = "".join(after_lines[index:])
    separator = "" if not suffix or suffix.startswith("\n") else "\n"
    result = before + replacement + separator + suffix
    if not result.endswith("\n"):
        result += "\n"
    return result


def _default_raw_catalog(rows: list[str]) -> str:
    table = "| Source | 설명 |\n|---|---|"
    if rows:
        table += "\n" + "\n".join(rows)
    return (
        "---\n"
        'schema_version: "llmwiki-1.0"\n'
        'type: "index"\n'
        'title: "Raw Sources"\n'
        'description: "Catalog of raw source notes used to synthesize backend LLMWiki knowledge"\n'
        'status: "current"\n'
        "---\n"
        "# Raw Sources\n\n"
        "이 catalog는 LLMWiki 합성 지식의 원문 근거를 가리킨다. "
        "`raw/` 문서는 현재 사실의 source of truth가 아니라, wiki 문서가 어떤 입력에서 만들어졌는지 "
        "추적하기 위한 evidence layer다.\n\n"
        "## Sources\n\n"
        f"{table}\n"
    )


def prepare_publish(root: Path) -> int:
    root = root.resolve()
    result = prepare_publish_tree(root)
    for warning in result.warnings:
        print(f"WARNING: {warning}")
    for error in result.errors:
        print(f"ERROR: {error}")
    if result.ok:
        print("LLMWiki publish staging prepared.")
        return 0
    print("LLMWiki publish staging failed.")
    return 1


def prepare_publish_tree(root: Path) -> ValidationResult:
    llmwiki_root = root / "llmwiki"
    publish_root = root / ".llmwiki-publish"
    content_root = publish_root / "content"
    errors: list[str] = []
    warnings: list[str] = []

    if not llmwiki_root.exists():
        return ValidationResult(errors=["missing llmwiki directory"], warnings=warnings)

    if publish_root.exists():
        shutil.rmtree(publish_root, ignore_errors=True)
    content_root.mkdir(parents=True)

    frontmatters: dict[Path, dict[str, object]] = {}
    for path in sorted(llmwiki_root.rglob("*.md")):
        relative = path.relative_to(root).as_posix()
        if "/templates/" in f"/{relative}":
            continue
        frontmatter = _frontmatter(path, errors)
        if frontmatter is None:
            continue
        frontmatters[path] = frontmatter

    included = [path for path, frontmatter in frontmatters.items() if _is_publishable(frontmatter)]
    included_set = {path.resolve() for path in included}
    for path in included:
        frontmatter = frontmatters[path]
        if _is_publishable(frontmatter):
            target = content_root / path.relative_to(llmwiki_root)
            target.parent.mkdir(parents=True, exist_ok=True)
            if frontmatter.get("type") == "index":
                target.write_text(
                    _filter_unpublished_markdown_links(path, root, included_set),
                    encoding="utf-8",
                )
            else:
                shutil.copyfile(path, target)
            _stage_linked_assets(path, root, llmwiki_root, content_root, errors, warnings)

    manifest = publish_root / "manifest.txt"
    manifest.write_text(
        "\n".join(path.relative_to(root).as_posix() for path in included) + "\n",
        encoding="utf-8",
    )
    return ValidationResult(errors=errors, warnings=warnings)


def build(root: Path) -> int:
    root = root.resolve()
    result = prepare_publish_tree(root)
    for warning in result.warnings:
        print(f"WARNING: {warning}")
    for error in result.errors:
        print(f"ERROR: {error}")
    if not result.ok:
        print("LLMWiki build aborted before Quartz because staging failed.")
        return 1

    quartz_root = root / "quartz"
    if not (quartz_root / "package.json").exists():
        print("LLMWiki publish staging prepared.")
        print("Quartz build skipped: missing quartz/package.json.")
        print("Clone or initialize Quartz under quartz/ before running a local Quartz build.")
        return 0

    quartz_content = quartz_root / "content"
    marker = quartz_content / ".llmwiki-managed"
    if quartz_content.exists() and not marker.exists():
        print("Quartz build aborted: quartz/content exists and is not LLMWiki-managed.")
        print(
            "Move existing Quartz content aside or add "
            "quartz/content/.llmwiki-managed deliberately."
        )
        return 1
    if quartz_content.exists():
        shutil.rmtree(quartz_content)
    shutil.copytree(root / ".llmwiki-publish" / "content", quartz_content)
    marker.write_text(
        "Generated from .llmwiki-publish/content by scripts/llmwiki build.\n",
        encoding="utf-8",
    )

    completed = subprocess.run(["npx", "quartz", "build"], cwd=quartz_root, text=True, check=False)
    return completed.returncode


def _validate_frontmatter(
    path: Path,
    root: Path,
    frontmatter: dict[str, object],
    seen_ids: dict[str, Path],
    errors: list[str],
    warnings: list[str],
) -> None:
    relative = path.relative_to(root).as_posix()
    doc_type = frontmatter.get("type")
    status = frontmatter.get("status")

    required = ["schema_version", "type", "title", "description", "status"]
    if doc_type != "index":
        required.extend(
            [
                "id",
                "owners",
                "tags",
                "related_docs",
                "verification",
                "created_at",
                "updated_at",
            ]
        )
        if doc_type not in {"glossary", "raw", "log"}:
            required.extend(["applies_to", "source_refs"])
    for field in required:
        if field not in frontmatter:
            errors.append(f"{relative}: missing required field: {field}")

    if frontmatter.get("schema_version") != "llmwiki-1.0":
        errors.append(f"{relative}: schema_version must be llmwiki-1.0")
    if doc_type not in SUPPORTED_TYPES:
        errors.append(f"{relative}: unsupported type: {doc_type}")
    if doc_type == "index" and status not in {"current", "superseded"}:
        errors.append(f"{relative}: index status must be current or superseded")
    elif doc_type != "index" and status not in VALID_STATUSES:
        errors.append(f"{relative}: invalid status: {status}")

    doc_id = frontmatter.get("id")
    if isinstance(doc_id, str):
        if doc_id in seen_ids:
            errors.append(
                f"{relative}: duplicate id {doc_id} also used by "
                f"{seen_ids[doc_id].relative_to(root).as_posix()}"
            )
        seen_ids[doc_id] = path

    if status == "superseded" and "superseded_by" not in frontmatter:
        errors.append(f"{relative}: superseded document must define superseded_by")

    if doc_type != "index":
        _validate_lists(path, root, frontmatter, errors)
        _validate_owners(path, root, frontmatter, warnings)
        _validate_source_layer(path, root, frontmatter, errors)
        _validate_raw_document(path, root, frontmatter, errors)
        _validate_document_reference_paths(path, root, frontmatter, errors)
        _validate_source_refs(path, root, frontmatter, errors, warnings)
        _validate_date_warning(path, root, frontmatter, warnings)
    elif "source_refs" in frontmatter:
        _validate_lists(path, root, frontmatter, errors)
        _validate_source_refs(path, root, frontmatter, errors, warnings)


def _validate_lists(
    path: Path,
    root: Path,
    frontmatter: dict[str, object],
    errors: list[str],
) -> None:
    relative = path.relative_to(root).as_posix()
    for field in ("owners", "tags", "applies_to", "source_refs", "related_docs", "ingested_into"):
        if field in frontmatter and not isinstance(frontmatter[field], list):
            errors.append(f"{relative}: {field} must be a list")


def _validate_owners(
    path: Path,
    root: Path,
    frontmatter: dict[str, object],
    warnings: list[str],
) -> None:
    relative = path.relative_to(root).as_posix()
    owners = frontmatter.get("owners", [])
    if isinstance(owners, list) and "implementer" in owners:
        warnings.append(f"{relative}: owners contains legacy placeholder 'implementer'")


def _validate_source_layer(
    path: Path,
    root: Path,
    frontmatter: dict[str, object],
    errors: list[str],
) -> None:
    relative = path.relative_to(root).as_posix()
    doc_type = frontmatter.get("type")
    source_layer = frontmatter.get("source_layer")
    if source_layer is None:
        return
    expected = "raw" if doc_type == "raw" else "wiki"
    if source_layer != expected:
        errors.append(f"{relative}: {doc_type} document source_layer must be {expected}")


def _validate_raw_document(
    path: Path,
    root: Path,
    frontmatter: dict[str, object],
    errors: list[str],
) -> None:
    if frontmatter.get("type") != "raw":
        return
    relative = path.relative_to(root).as_posix()
    if frontmatter.get("status") != "archived":
        errors.append(f"{relative}: raw document status must be archived")
    if frontmatter.get("source_layer") != "raw":
        errors.append(f"{relative}: raw document source_layer must be raw")
    event_type = frontmatter.get("event_type")
    if event_type is None:
        errors.append(f"{relative}: raw document must define event_type")
    elif event_type not in RAW_EVENT_TYPES:
        errors.append(
            f"{relative}: raw document event_type must be one of "
            f"{', '.join(sorted(RAW_EVENT_TYPES))}"
        )
    sensitivity = frontmatter.get("sensitivity")
    if sensitivity is None:
        errors.append(f"{relative}: raw document must define sensitivity")
    elif sensitivity not in RAW_SENSITIVITY_LEVELS:
        errors.append(
            f"{relative}: raw document sensitivity must be one of "
            f"{', '.join(sorted(RAW_SENSITIVITY_LEVELS))}"
        )
    synthesis_status = frontmatter.get("synthesis_status")
    if synthesis_status not in RAW_SYNTHESIS_STATUSES:
        errors.append(f"{relative}: raw document synthesis_status must be pending, ingested, or blocked")
    ingested_into = frontmatter.get("ingested_into")
    if not isinstance(ingested_into, list):
        errors.append(f"{relative}: raw document must define ingested_into as a list")
    elif synthesis_status == "ingested" and not ingested_into:
        errors.append(f"{relative}: ingested raw document must define non-empty ingested_into")
    if synthesis_status == "blocked":
        body = _body(path.read_text(encoding="utf-8"))
        if not _markdown_section_has_content(body, "Blocked Reason"):
            errors.append(f"{relative}: blocked raw document must explain ## Blocked Reason")


def _validate_document_reference_paths(
    path: Path,
    root: Path,
    frontmatter: dict[str, object],
    errors: list[str],
) -> None:
    relative = path.relative_to(root).as_posix()
    for field in ("related_docs", "ingested_into"):
        refs = frontmatter.get(field)
        if not isinstance(refs, list):
            continue
        for ref in refs:
            if not isinstance(ref, str):
                continue
            target = (path.parent / ref).resolve()
            try:
                target.relative_to(root.resolve())
            except ValueError:
                errors.append(f"{relative}: {field} target escapes repo: {ref}")
                continue
            if not target.exists():
                errors.append(f"{relative}: {field} target does not exist: {ref}")
            elif not target.is_file():
                errors.append(f"{relative}: {field} target must be a file: {ref}")


def _validate_source_refs(
    path: Path,
    root: Path,
    frontmatter: dict[str, object],
    errors: list[str],
    warnings: list[str],
) -> None:
    relative = path.relative_to(root).as_posix()
    source_refs = frontmatter.get("source_refs")
    if not isinstance(source_refs, list):
        return
    for index, source_ref in enumerate(source_refs):
        if not isinstance(source_ref, dict):
            errors.append(f"{relative}: source_refs[{index}] must be an object")
            continue
        kind = source_ref.get("kind")
        ref_path = source_ref.get("path")
        if not kind:
            errors.append(f"{relative}: source_refs[{index}] missing kind")
        if kind in {"code", "test"}:
            if not isinstance(ref_path, str):
                errors.append(f"{relative}: source_refs[{index}] missing path")
            elif not (root / ref_path).exists():
                errors.append(f"{relative}: source path does not exist: {ref_path}")
            elif (root / ref_path).stat().st_mtime > path.stat().st_mtime:
                warnings.append(f"{relative}: source path is newer than document: {ref_path}")
        elif kind == "raw":
            if not isinstance(ref_path, str):
                errors.append(f"{relative}: source_refs[{index}] missing path")
            elif not (root / ref_path).exists():
                errors.append(f"{relative}: source_refs[{index}] raw path does not exist: {ref_path}")
            else:
                try:
                    (root / ref_path).resolve().relative_to((root / "llmwiki" / "raw").resolve())
                except ValueError:
                    errors.append(
                        f"{relative}: source_refs[{index}] raw path must stay under llmwiki/raw: {ref_path}"
                    )


def _validate_date_warning(
    path: Path,
    root: Path,
    frontmatter: dict[str, object],
    warnings: list[str],
) -> None:
    review_after = frontmatter.get("review_after")
    if not isinstance(review_after, str):
        return
    try:
        parsed = date.fromisoformat(review_after)
    except ValueError:
        warnings.append(f"{path.relative_to(root).as_posix()}: invalid review_after date")
        return
    if parsed < date.today():
        warnings.append(f"{path.relative_to(root).as_posix()}: review_after has passed")


def _validate_markdown_links(path: Path, root: Path, errors: list[str]) -> None:
    text = _body(path.read_text(encoding="utf-8"))
    for match in MARKDOWN_LINK_PATTERN.finditer(text):
        target = match.group(1).split("#", 1)[0]
        if not target or _is_external_link(target):
            continue
        target_path = (path.parent / target).resolve()
        try:
            target_path.relative_to(root.resolve())
        except ValueError:
            errors.append(
                f"{path.relative_to(root).as_posix()}: markdown link escapes repo: {target}"
            )
            continue
        if not target_path.exists():
            errors.append(
                f"{path.relative_to(root).as_posix()}: broken markdown link: {target}"
            )


def _validate_placeholders(path: Path, root: Path, errors: list[str]) -> None:
    text = _body(path.read_text(encoding="utf-8"))
    if PLACEHOLDER_PATTERN.search(text):
        errors.append(f"{path.relative_to(root).as_posix()}: placeholder text remains")


def _validate_secret_patterns(path: Path, root: Path, warnings: list[str]) -> None:
    text = _body(path.read_text(encoding="utf-8"))
    if SECRET_PATTERN.search(text):
        warnings.append(f"{path.relative_to(root).as_posix()}: possible secret pattern")


def _validate_raw_secret_patterns(path: Path, root: Path, errors: list[str]) -> None:
    text = path.read_text(encoding="utf-8")
    if SECRET_PATTERN.search(text):
        errors.append(f"{path.relative_to(root).as_posix()}: raw document contains possible secret pattern")


def _validate_user_facing_body_language(path: Path, root: Path, errors: list[str]) -> None:
    text = _body(path.read_text(encoding="utf-8"))
    in_code_block = False
    for line_number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            in_code_block = not in_code_block
            continue
        if in_code_block or not stripped or stripped.startswith("#"):
            continue

        prose = _normalize_language_check_line(stripped)
        if not prose or HANGUL_PATTERN.search(prose):
            continue

        latin_words = LATIN_WORD_PATTERN.findall(prose)
        if len(latin_words) >= 4:
            errors.append(
                f"{path.relative_to(root).as_posix()}:{line_number}: "
                f"user-facing body prose must be Korean"
            )


def _normalize_language_check_line(line: str) -> str:
    if _is_data_example_line(line):
        return ""
    if _is_table_header_like_line(line):
        return ""
    line = re.sub(r"`[^`]*`", " ", line)
    line = re.sub(r"https?://\S+", " ", line)
    line = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", line)
    line = re.sub(r"\[[^\]]+\]\([^)]+\)", " ", line)
    line = re.sub(r"^\s*[-*+]\s+", "", line)
    line = re.sub(r"^\s*\d+\.\s+", "", line)
    line = line.strip()
    if not line:
        return ""
    if set(line) <= {"-", "|", ":", " "}:
        return ""
    return line


def _is_data_example_line(line: str) -> bool:
    stripped = line.strip()
    if stripped in {"{", "}", "[", "]", "},", "],"}:
        return True
    if re.match(r'^"[^"]+"\s*:', stripped):
        return True
    return False


def _is_table_header_like_line(line: str) -> bool:
    stripped = line.strip()
    if not (stripped.startswith("|") and stripped.endswith("|")):
        return False
    cells = [cell.strip() for cell in stripped.strip("|").split("|")]
    if not cells:
        return False
    for cell in cells:
        cell = re.sub(r"`[^`]*`", " ", cell)
        cell = re.sub(r"\[[^\]]+\]\([^)]+\)", " ", cell)
        if HANGUL_PATTERN.search(cell):
            continue
        if len(LATIN_WORD_PATTERN.findall(cell)) > 2:
            return False
    return True


def _validate_isolated_documents(llmwiki_root: Path, root: Path, warnings: list[str]) -> None:
    docs = [
        path
        for path in sorted(llmwiki_root.rglob("*.md"))
        if "/templates/" not in f"/{path.relative_to(root).as_posix()}"
    ]
    incoming: set[Path] = set()
    for path in docs:
        text = path.read_text(encoding="utf-8")
        frontmatter = _frontmatter(path, []) or {}
        for related_doc in frontmatter.get("related_docs", []):
            if isinstance(related_doc, str):
                incoming.add((path.parent / related_doc).resolve())
        for match in MARKDOWN_LINK_PATTERN.finditer(_body(text)):
            target = match.group(1).split("#", 1)[0]
            if not target or _is_external_link(target):
                continue
            incoming.add((path.parent / target).resolve())
    for path in docs:
        frontmatter = _frontmatter(path, []) or {}
        if frontmatter.get("type") == "index":
            continue
        if path.resolve() not in incoming:
            warnings.append(f"{path.relative_to(root).as_posix()}: isolated document")


def _validate_raw_catalog(llmwiki_root: Path, root: Path, errors: list[str]) -> None:
    raw_root = llmwiki_root / "raw"
    if not raw_root.exists():
        return
    index_path = raw_root / "index.md"
    if not index_path.exists():
        errors.append("missing raw catalog: llmwiki/raw/index.md")
        return
    catalog_text = _body(index_path.read_text(encoding="utf-8"))
    linked_targets: set[Path] = set()
    for match in MARKDOWN_LINK_PATTERN.finditer(catalog_text):
        target = match.group(1).split("#", 1)[0]
        if not target or _is_external_link(target):
            continue
        linked_targets.add((index_path.parent / target).resolve())
    for raw_path in sorted(raw_root.glob("*.md")):
        if raw_path.name == "index.md":
            continue
        if raw_path.resolve() not in linked_targets:
            errors.append(f"{raw_path.relative_to(root).as_posix()}: raw document missing from llmwiki/raw/index.md")


def _validate_skill_sync(root: Path, errors: list[str]) -> None:
    source_root = root / "agent-skills"
    if not source_root.exists():
        errors.append("missing agent-skills directory")
        return
    for source_file in sorted(source_root.glob("*/SKILL.md")):
        source_text = source_file.read_text(encoding="utf-8")
        relative = source_file.relative_to(source_root)
        for target_root in (root / ".agents" / "skills", root / ".claude" / "skills"):
            target_file = target_root / relative
            if not target_file.exists():
                errors.append(f"missing skill copy: {target_file.relative_to(root)}")
            elif target_file.read_text(encoding="utf-8") != source_text:
                errors.append(f"Skill copy mismatch: {target_file.relative_to(root)}")


def _validate_pr_template(root: Path, errors: list[str]) -> None:
    template_path = root / ".github" / "PULL_REQUEST_TEMPLATE.md"
    if not template_path.exists():
        lowercase_template_path = root / ".github" / "pull_request_template.md"
        if lowercase_template_path.exists():
            template_path = lowercase_template_path
    if not template_path.exists():
        errors.append("missing PR template: .github/PULL_REQUEST_TEMPLATE.md")
        return
    text = template_path.read_text(encoding="utf-8")
    required = [
        "## Knowledge impact",
        "### Rationale",
        "### Related LLMWiki documents",
        "### Review ownership",
        "### Unresolved context",
    ]
    for heading in required:
        if heading not in text:
            if heading == "## Knowledge impact":
                errors.append("missing Knowledge impact section")
            else:
                errors.append(f"missing PR template heading: {heading}")
    if "- [ ]" not in text:
        errors.append("PR template must include Knowledge impact checkboxes")
    if _has_checked_no_knowledge_change(text) and not _section_has_content(text, "Rationale"):
        errors.append("No knowledge change requires a concrete rationale")


def _has_checked_no_knowledge_change(text: str) -> bool:
    return bool(re.search(r"(?im)^-\s+\[[xX]\]\s+No knowledge change\s*$", text))


def _section_has_content(text: str, heading: str) -> bool:
    match = re.search(rf"(?im)^###\s+{re.escape(heading)}\s*$", text)
    if not match:
        return False
    next_heading = re.search(r"(?m)^###\s+", text[match.end() :])
    if next_heading is None:
        section = text[match.end() :]
    else:
        section = text[match.end() : match.end() + next_heading.start()]
    section = re.sub(r"<!--.*?-->", "", section, flags=re.DOTALL)
    return bool(section.strip())


def _markdown_section_has_content(text: str, heading: str) -> bool:
    match = re.search(rf"(?im)^##\s+{re.escape(heading)}\s*$", text)
    if not match:
        return False
    next_heading = re.search(r"(?m)^##\s+", text[match.end() :])
    if next_heading is None:
        section = text[match.end() :]
    else:
        section = text[match.end() : match.end() + next_heading.start()]
    section = re.sub(r"<!--.*?-->", "", section, flags=re.DOTALL)
    return bool(section.strip())


def _is_publishable(frontmatter: dict[str, object]) -> bool:
    doc_type = frontmatter.get("type")
    status = frontmatter.get("status")
    if doc_type == "index":
        return status == "current"
    return status in {"current", "superseded", "deprecated"}


def _stage_linked_assets(
    path: Path,
    root: Path,
    llmwiki_root: Path,
    content_root: Path,
    errors: list[str],
    warnings: list[str],
) -> None:
    text = _body(path.read_text(encoding="utf-8"))
    for match in MARKDOWN_LINK_PATTERN.finditer(text):
        target = match.group(1).split("#", 1)[0]
        if not target or _is_external_link(target) or target.endswith(".md"):
            continue
        source = (path.parent / target).resolve()
        try:
            source.relative_to(root.resolve())
        except ValueError:
            errors.append(
                f"{path.relative_to(root).as_posix()}: asset link escapes repo: {target}"
            )
            continue
        if not source.exists():
            errors.append(f"{path.relative_to(root).as_posix()}: broken asset link: {target}")
            continue
        if source.suffix.lower() not in PUBLISH_ASSET_SUFFIXES:
            errors.append(
                f"{path.relative_to(root).as_posix()}: disallowed publish asset: {target}"
            )
            continue
        try:
            source_relative = source.relative_to(llmwiki_root.resolve())
        except ValueError:
            warnings.append(
                f"{path.relative_to(root).as_posix()}: "
                f"linked asset outside llmwiki not staged: {target}"
            )
            continue
        destination = content_root / source_relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)


def _filter_unpublished_markdown_links(path: Path, root: Path, included_set: set[Path]) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    kept: list[str] = []
    for line in lines:
        should_keep = True
        for match in MARKDOWN_LINK_PATTERN.finditer(line):
            target = match.group(1).split("#", 1)[0]
            if not target or _is_external_link(target) or not target.endswith(".md"):
                continue
            target_path = (path.parent / target).resolve()
            try:
                target_path.relative_to(root.resolve())
            except ValueError:
                continue
            if target_path not in included_set:
                should_keep = False
                break
        if should_keep:
            kept.append(line)
    return "\n".join(kept).rstrip() + "\n"


def _frontmatter(path: Path, errors: list[str]) -> dict[str, object] | None:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        errors.append(f"{path.as_posix()}: missing YAML frontmatter")
        return None
    end = text.find("\n---\n", 4)
    if end == -1:
        errors.append(f"{path.as_posix()}: unclosed YAML frontmatter")
        return None
    return _parse_yaml_subset(text[4:end].splitlines())


def _body(text: str) -> str:
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            return text[end + 5 :]
    return text


def _parse_yaml_subset(lines: list[str]) -> dict[str, object]:
    result: dict[str, object] = {}
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip() or line.startswith(" "):
            index += 1
            continue
        key, raw_value = _split_key_value(line)
        if raw_value:
            result[key] = _parse_scalar(raw_value)
            index += 1
            continue
        nested, index = _parse_nested(lines, index + 1, indent=2)
        result[key] = nested
    return result


def _parse_nested(lines: list[str], index: int, *, indent: int) -> tuple[object, int]:
    prefix = " " * indent
    if index >= len(lines) or not lines[index].startswith(prefix):
        return {}, index
    if lines[index].startswith(prefix + "- "):
        return _parse_list(lines, index, indent=indent)
    nested: dict[str, object] = {}
    while index < len(lines) and lines[index].startswith(prefix):
        line = lines[index][indent:]
        if not line.strip():
            index += 1
            continue
        key, raw_value = _split_key_value(line)
        if raw_value:
            nested[key] = _parse_scalar(raw_value)
            index += 1
        else:
            value, index = _parse_nested(lines, index + 1, indent=indent + 2)
            nested[key] = value
    return nested, index


def _parse_list(lines: list[str], index: int, *, indent: int) -> tuple[list[object], int]:
    prefix = " " * indent
    items: list[object] = []
    while index < len(lines) and lines[index].startswith(prefix + "- "):
        raw_item = lines[index][indent + 2 :]
        if ": " in raw_item or raw_item.endswith(":"):
            item: dict[str, object] = {}
            key, raw_value = _split_key_value(raw_item)
            if raw_value:
                item[key] = _parse_scalar(raw_value)
                index += 1
            else:
                value, index = _parse_nested(lines, index + 1, indent=indent + 4)
                item[key] = value
            while index < len(lines) and lines[index].startswith(" " * (indent + 2)):
                subline = lines[index][indent + 2 :]
                if not subline.strip():
                    index += 1
                    continue
                subkey, subvalue = _split_key_value(subline)
                if subvalue:
                    item[subkey] = _parse_scalar(subvalue)
                    index += 1
                else:
                    value, index = _parse_nested(lines, index + 1, indent=indent + 4)
                    item[subkey] = value
            items.append(item)
        else:
            items.append(_parse_scalar(raw_item))
            index += 1
    return items, index


def _split_key_value(line: str) -> tuple[str, str]:
    if ":" not in line:
        return line.strip(), ""
    key, value = line.split(":", 1)
    return key.strip(), value.strip()


def _parse_scalar(value: str) -> object:
    if value == "null":
        return None
    if value == "[]":
        return []
    if value.startswith('"') and value.endswith('"'):
        return value[1:-1]
    if value.startswith("'") and value.endswith("'"):
        return value[1:-1]
    return value


def _is_external_link(target: str) -> bool:
    return bool(re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="llmwiki")
    subparsers = parser.add_subparsers(dest="command")

    validate_parser = subparsers.add_parser("validate")
    validate_parser.add_argument("--root", default=".")
    validate_parser.add_argument("--changed-only", action="store_true")
    validate_parser.add_argument("--base")

    stale_parser = subparsers.add_parser("stale")
    stale_parser.add_argument("--root", default=".")

    impact_parser = subparsers.add_parser("impact")
    impact_parser.add_argument("--root", default=".")
    impact_parser.add_argument("--base")
    impact_parser.add_argument("--head")

    maintain_parser = subparsers.add_parser("maintain")
    maintain_parser.add_argument("--root", default=".")
    maintain_parser.add_argument("--json", action="store_true", dest="as_json")
    maintain_parser.add_argument("--fix-catalog", action="store_true")
    maintain_parser.add_argument("--include-archive-candidates", action="store_true")

    publish_parser = subparsers.add_parser("prepare-publish")
    publish_parser.add_argument("--root", default=".")

    build_parser = subparsers.add_parser("build")
    build_parser.add_argument("--root", default=".")

    return parser


def copy_tree_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
