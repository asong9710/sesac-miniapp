"""공공임대와 분양 청약 공고 처리에 공통으로 쓰는 자료형."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any, Literal

RuleState = Literal["candidate", "verified", "missing", "conflict", "not_applicable"]
CheckState = Literal["satisfied", "not_satisfied", "unknown"]


@dataclass(frozen=True)
class NoticeKey:
    provider: str
    source_id: str


@dataclass(frozen=True)
class Attachment:
    path: str
    sha256: str
    role: str = "unknown"
    source_url: str = ""
    media_type: str = "application/pdf"
    title: str = ""


@dataclass(frozen=True)
class FetchedAttachment:
    """동기화 중 이미 내려받은 첨부 바이트를 분석으로 전달한다."""
    title: str
    source_url: str
    media_type: str
    data: bytes


@dataclass
class NoticeBundle:
    key: NoticeKey
    version: str
    attachments: list[Attachment]
    status: str = "discovered"
    facts: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Evidence:
    document_sha256: str
    pdf_page: int
    quote: str
    source_url: str = ""
    printed_page: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    table_id: str | None = None
    row: int | None = None
    column: int | None = None
    fetched_at: str | None = None
    scope_page: int | None = None
    scope_quote: str | None = None
    scope_bbox: tuple[float, float, float, float] | None = None


@dataclass
class Rule:
    rule_id: str
    program: str
    route: str
    target_group: str
    field: str
    operator: str
    value: Any
    unit: str
    evidence_ids: list[str] = field(default_factory=list)
    state: RuleState = "candidate"
    subject: str = ""
    household_definition: str = ""
    reference_date: str | None = None
    all_of: list[str] = field(default_factory=list)
    any_of: list[str] = field(default_factory=list)
    exceptions: list[str] = field(default_factory=list)
    missing_dependencies: list[str] = field(default_factory=list)
    unit_scope: str = ""
    effective_period: str = ""
    correction: dict[str, Any] | None = None
    scope_constraints: dict[str, Any] = field(default_factory=dict)


@dataclass
class RuleSet:
    notice_key: NoticeKey
    version: str
    rules: list[Rule]
    evidence: dict[str, Evidence] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)


@dataclass
class ValidationReport:
    passed: bool
    verified_rule_ids: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    missing_fields: list[str] = field(default_factory=list)


@dataclass
class RuleSourceSnapshot:
    """현재 공고 버전에서 사용자 판정이 소비할 규칙 출처를 명시한다."""
    key: NoticeKey
    bundle_version: str
    engine: Literal["legacy", "normalized", "none"]
    state: Literal["ready", "pending", "missing", "conflict", "superseded", "cancelled", "error"]
    evidence_version: str = ""
    evaluator_version: str = ""
    rules: RuleSet | None = None
    legacy_source: dict[str, Any] | None = None
    issues: list[str] = field(default_factory=list)
    snapshot_id: str = ""
    approval_id: str = ""
    approval_kind: Literal["agent_review", "legacy_attestation"] | str = ""


@dataclass
class Profile:
    values: dict[str, Any]


@dataclass
class EligibilityResult:
    state: CheckState
    reasons: list[str] = field(default_factory=list)
    missing_inputs: list[str] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)
    route: str | None = None
    checks: list[dict[str, Any]] = field(default_factory=list)


def load_manifest(root: Path) -> list[NoticeBundle]:
    """골든 자료 목록을 읽고 같은 기관·원문 해시의 중복을 제거한다."""
    root = Path(root)
    path = root / "document_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    bundles: list[NoticeBundle] = []
    seen: set[tuple[str, str]] = set()
    for item in manifest.get("documents", []):
        provider = str(item.get("provider") or "unknown")
        digest = str(item.get("sha256") or "")
        if not digest:
            raise ValueError(f"문서 해시가 없습니다: {item.get('path', '')}")
        identity = (provider, digest)
        if identity in seen:
            continue
        seen.add(identity)
        source_id = str(item.get("source_id") or digest[:16])
        attachment = Attachment(
            path=str(item["path"]), sha256=digest,
            role=str(item.get("role") or "unknown"),
            source_url=str(item.get("source_url") or ""),
            media_type=str(item.get("media_type") or "application/pdf"),
        )
        bundles.append(NoticeBundle(
            key=NoticeKey(provider, source_id), version=digest,
            attachments=[attachment], status=str(item.get("status") or "discovered"),
            facts=dict(item.get("facts") or {}),
            metadata={k: v for k, v in item.items() if k not in {
                "provider", "source_id", "path", "sha256", "role", "source_url",
                "media_type", "status", "facts"}},
        ))
    return bundles
