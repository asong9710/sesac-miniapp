import json
from pathlib import Path

from notice_contracts import load_manifest


def test_manifest_deduplicates_identical_documents(tmp_path):
    first = tmp_path / "one.pdf"
    second = tmp_path / "copy.pdf"
    first.write_bytes(b"same source")
    second.write_bytes(b"same source")
    manifest = tmp_path / "document_manifest.json"
    manifest.write_text(json.dumps({"documents": [
        {"path": "one.pdf", "sha256": "same", "page_count": 2, "provider": "sample"},
        {"path": "copy.pdf", "sha256": "same", "page_count": 2, "provider": "sample"},
    ]}))

    bundles = load_manifest(tmp_path)

    assert len(bundles) == 1
    assert bundles[0].attachments[0].path == "one.pdf"


def test_manifest_keeps_zero_distinct_from_missing_value(tmp_path):
    (tmp_path / "document_manifest.json").write_text(json.dumps({"documents": [
        {"path": "zero.pdf", "sha256": "zero", "page_count": 1, "provider": "sample",
         "facts": {"deposit_won": 0}},
        {"path": "missing.pdf", "sha256": "missing", "page_count": 1, "provider": "sample",
         "facts": {}},
    ]}))

    bundles = load_manifest(tmp_path)

    by_path = {bundle.attachments[0].path: bundle.facts for bundle in bundles}
    assert by_path["zero.pdf"]["deposit_won"] == 0
    assert "deposit_won" not in by_path["missing.pdf"]


def test_repository_manifest_lists_local_pdf_examples():
    root = Path(__file__).resolve().parent / "data" / "goldens"
    if not (root / "document_manifest.json").exists():
        import pytest
        pytest.skip("로컬 공고문 목록 예제가 없는 환경입니다.")

    bundles = load_manifest(root)

    assert len(bundles) == 10
    assert all(bundle.attachments[0].path.endswith(".pdf") for bundle in bundles)
    assert all(bundle.status == "local_sample" for bundle in bundles)
