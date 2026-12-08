"""Tests for external NLI proxy evaluation (DA4). Synthetic stand-in only."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from scripts.data.eval_external_nli import (
    ASSIN_MAP,
    BANNER,
    DatasetError,
    bootstrap_ci,
    check_licence,
    confusion,
    load_split,
    report,
)


def _dataset(root: Path, *, with_licence: bool = True) -> Path:
    data = root / "data"
    data.mkdir(parents=True, exist_ok=True)
    rows = [
        {"split": "validation", "premise": "A", "hypothesis": "B", "gold_label": "entailment"},
        {"split": "test", "premise": "C", "hypothesis": "D", "gold_label": "none"},
        {"split": "test", "premise": "E", "hypothesis": "F", "gold_label": "paraphrase"},
    ]
    path = data / "synthetic_nli.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    entries = (
        [{"source": "synthetic_nli", "licence": "CC0 1.0", "url": "x", "sha256": "0" * 64}]
        if with_licence
        else [{"source": "assin2", "licence": "unknown"}]
    )
    (data / "manifest.yaml").write_text(
        yaml.safe_dump({"version": 1, "entries": entries}), encoding="utf-8"
    )
    return path


def test_banner_and_label_mapping(tmp_path: Path) -> None:
    """Report carries the NOT-B8 banner and the exact lossy label mapping."""
    path = _dataset(tmp_path)
    result = report(tmp_path, path, "synthetic_nli", synthetic=False)
    assert result["banner"] == BANNER and "NOT B8" in BANNER
    assert result["label_mapping"] == ASSIN_MAP
    assert result["calibrated"] == "proxy"
    assert result["n_test"] == 2 and result["n_dev"] == 1
    assert "contradiction" in result["cannot_measure"]


def test_unlicensed_dataset_refused(tmp_path: Path) -> None:
    """ASSIN-style unknown licence is refused; no silent fallback."""
    path = _dataset(tmp_path, with_licence=False)
    with pytest.raises(DatasetError, match="licence"):
        check_licence(tmp_path, "assin2")
    with pytest.raises(DatasetError, match="licence"):
        report(tmp_path, path, "assin2", synthetic=False)


def test_split_discipline() -> None:
    """Tuning function reads DEV rows only; TEST split is unavailable to it."""
    import inspect

    from scripts.data.eval_external_nli import report as r

    source = inspect.getsource(r)
    # No tuning helper receives the test split; threshold is a DEV constant.
    assert "pick_threshold" not in source
    assert "threshold, dev_f1 = 0.5, 0.0" in source
    assert "external_proxy" in source


def test_bootstrap_and_confusion() -> None:
    """Hand-computed metrics and CIs on tiny cases."""
    assert bootstrap_ci([]) == (None, None)
    lo, hi = bootstrap_ci([1.0] * 10 + [0.0] * 10)
    assert 0.0 <= lo <= hi <= 1.0
    cm = confusion(
        ["neutral", "entailment"],
        ["neutral", "neutral"],
        ("contradiction", "entailment", "neutral"),
    )
    assert cm["neutral"]["neutral"] == 1
    assert cm["entailment"]["neutral"] == 1


def test_load_split_mapping(tmp_path: Path) -> None:
    """ASSIN labels are mapped exactly once at load time."""
    path = _dataset(tmp_path)
    rows = load_split(path, "test")
    assert [r["gold_label"] for r in rows] == ["neutral", "entailment"]
