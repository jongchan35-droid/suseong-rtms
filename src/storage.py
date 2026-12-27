from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from src.models import Snapshot


def load_snapshot(path: Path) -> Snapshot | None:
    """기존 data/trades.json 스냅샷을 로드한다. 파일이 없으면 None을 반환한다."""
    if not path.exists():
        return None

    with path.open("r", encoding="utf-8") as fp:
        raw = json.load(fp)
    return Snapshot.from_dict(raw)


def save_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    """임시 파일에 기록 후 os.replace로 원자적 교체를 수행한다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")

    try:
        with tmp_path.open("w", encoding="utf-8") as fp:
            json.dump(payload, fp, ensure_ascii=False, indent=2)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def save_snapshot(path: Path, snapshot: Snapshot) -> None:
    """스냅샷 객체를 JSON 파일에 원자적으로 저장한다."""
    save_json_atomic(path, snapshot.to_dict())


def save_summary(path: Path, summary: dict[str, Any]) -> None:
    """실행 요약 리포트를 JSON 파일에 원자적으로 저장한다."""
    save_json_atomic(path, summary)
