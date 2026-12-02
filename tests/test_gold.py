"""Gold dataset schema and evidence anchoring (offline)."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from scripts.evals.gold import (
    Evidence,
    GoldProduct,
    GoldValue,
    anchor_quote,
    collect_gold_files,
    main,
    markdown_sha256,
    validate_gold_file,
    write_offsets,
)

TEXT = "# Hogar\n\nEl plazo de carencia es de 30 días.\n\nNo se cubren daños por guerra.\n"
SHA = markdown_sha256(TEXT)


def evidence(quote: str, **kwargs) -> dict:
    return {"doc_sha256": SHA, "quote": quote, "start": None, "end": None, **kwargs}


def gold_dict(**overrides) -> dict:
    base = {
        "product_id": "urn:X0001-01",
        "company_key": "X0001",
        "product_name": "hogar",
        "documents": [{"filename": "cg.pdf", "doc_sha256": SHA, "doc_type": "general_conditions"}],
        "scalars": {
            "obligations.claim_notification_deadline_days": {
                "value": 30,
                "evidence": [evidence("carencia es de 30 días")],
            },
            "contract_terms.cancellation_notice_days_insurer": {"value": None},
        },
        "lists": {
            "exclusions": [
                {"value": {"description": "guerra"}, "evidence": [evidence("No se cubren daños por guerra.")]}
            ]
        },
    }
    base.update(overrides)
    return base


@pytest.fixture
def gold_dir(tmp_path):
    (tmp_path / "markdown").mkdir()
    (tmp_path / "markdown" / f"{SHA}.md").write_text(TEXT, encoding="utf-8")
    return tmp_path


def write(gold_dir: Path, data: dict, name="X0001_hogar.json") -> Path:
    path = gold_dir / name
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def test_template_is_schema_valid():
    template = Path(__file__).parent.parent / "data" / "gold" / "_template.json"
    GoldProduct.model_validate_json(template.read_text(encoding="utf-8"))


def test_evidence_offsets_must_match_quote_length():
    with pytest.raises(ValidationError):
        Evidence(doc_sha256=SHA, quote="abc", start=0, end=5)
    with pytest.raises(ValidationError):
        Evidence(doc_sha256=SHA, quote="abc", start=0)
    assert Evidence(doc_sha256=SHA, quote="abc", start=2, end=5).end == 5


def test_non_null_value_requires_evidence():
    with pytest.raises(ValidationError):
        GoldValue(value=30)
    assert GoldValue(value=None).evidence == []  # "the documents say nothing" needs no quote


def test_anchor_checks_stored_offsets_when_hash_matches():
    quote = "30 días"
    start = TEXT.index(quote)
    ok = anchor_quote(
        TEXT, Evidence(doc_sha256=SHA, quote=quote, start=start, end=start + len(quote)), hash_matches=True
    )
    assert (ok.start, ok.end, ok.re_anchored) == (start, start + len(quote), False)
    with pytest.raises(ValueError, match="do not point"):
        anchor_quote(TEXT, Evidence(doc_sha256=SHA, quote=quote, start=0, end=len(quote)), hash_matches=True)


def test_anchor_re_anchors_by_searching_the_quote_when_hash_differs():
    regenerated = "PREAMBLE\n\n" + TEXT
    quote = "30 días"
    old_start = TEXT.index(quote)
    anchor = anchor_quote(
        regenerated,
        Evidence(doc_sha256=SHA, quote=quote, start=old_start, end=old_start + len(quote)),
        hash_matches=False,
    )
    assert regenerated[anchor.start : anchor.end] == quote
    assert anchor.re_anchored and anchor.start == old_start + len("PREAMBLE\n\n")
    with pytest.raises(ValueError, match="not found"):
        anchor_quote("other text", Evidence(doc_sha256=SHA, quote=quote), hash_matches=False)


def test_anchor_prefers_the_occurrence_closest_to_the_old_offset():
    text = "A" + "x" * 10 + "dup" + "y" * 10 + "dup" + "z"
    second = text.rindex("dup")
    anchor = anchor_quote(
        text, Evidence(doc_sha256=SHA, quote="dup", start=second - 1, end=second + 2), hash_matches=False
    )
    assert anchor.start == second


def test_validate_and_write_offsets_roundtrip(gold_dir):
    path = write(gold_dir, gold_dict())
    assert validate_gold_file(path, gold_dir / "markdown") == []  # offsets are optional

    assert write_offsets(path, gold_dir / "markdown") == 2
    saved = GoldProduct.model_validate_json(path.read_text(encoding="utf-8"))
    for ev in saved.evidence_items():
        assert TEXT[ev.start : ev.end] == ev.quote
    assert write_offsets(path, gold_dir / "markdown") == 0  # idempotent
    assert validate_gold_file(path, gold_dir / "markdown") == []


def test_validator_reports_problems(gold_dir):
    data = gold_dict()
    data["scalars"]["obligations.claim_notification_deadline_days"]["evidence"][0]["quote"] = "texto que no existe"
    problems = validate_gold_file(write(gold_dir, data), gold_dir / "markdown")
    assert any("quote not found" in p for p in problems)

    missing = gold_dict(documents=[{"filename": "x.pdf", "doc_sha256": "a" * 64}])
    assert any(
        "is not committed" in p for p in validate_gold_file(write(gold_dir, missing, "m.json"), gold_dir / "markdown")
    )

    unknown = gold_dict(lists={"nope": []})
    assert any(
        "invalid schema" in p for p in validate_gold_file(write(gold_dir, unknown, "u.json"), gold_dir / "markdown")
    )

    (gold_dir / "markdown" / f"{SHA}.md").write_text(TEXT + "tampered", encoding="utf-8")
    assert any(
        "does not hash" in p for p in validate_gold_file(write(gold_dir, gold_dict(), "t.json"), gold_dir / "markdown")
    )


REPO_GOLD_DIR = Path(__file__).parent.parent / "data" / "gold"
TEMPLATE = REPO_GOLD_DIR / "_template.json"


def test_collect_gold_files_skips_underscore_prefixed_names(tmp_path):
    (tmp_path / "C0001_hogar.json").write_text("{}", encoding="utf-8")
    (tmp_path / "_template.json").write_text("{}", encoding="utf-8")
    (tmp_path / "_notes.json").write_text("{}", encoding="utf-8")

    files, skipped = collect_gold_files([], gold_dir=tmp_path)
    assert [path.name for path in files] == ["C0001_hogar.json"]
    assert {path.name for path in skipped} == {"_template.json", "_notes.json"}

    only_template = tmp_path / "_template.json"
    files, skipped = collect_gold_files([only_template])
    assert files == []
    assert skipped == [only_template]


def test_main_skips_template_when_glob_includes_it(capsys):
    paths = sorted(str(path) for path in REPO_GOLD_DIR.glob("*.json"))
    assert str(TEMPLATE) in paths
    assert main(paths) == 0
    captured = capsys.readouterr()
    assert "skipping _template.json" in captured.out
    assert "ERROR" not in captured.err


def test_main_skips_when_only_the_template_is_passed(capsys):
    before = TEMPLATE.read_text(encoding="utf-8")
    assert main(["--write-offsets", str(TEMPLATE)]) == 0
    assert TEMPLATE.read_text(encoding="utf-8") == before
    captured = capsys.readouterr()
    assert "skipping _template.json" in captured.out
    assert "0 gold file(s) checked, 0 problem(s)" in captured.out
    assert "offset(s) written" not in captured.out
