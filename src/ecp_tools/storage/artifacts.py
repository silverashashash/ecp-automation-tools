from __future__ import annotations

import hashlib
import re
import shutil
import unicodedata
import zipfile
from pathlib import Path
from typing import BinaryIO, Sequence


_UNSAFE_FILENAME = re.compile(r"[\\/:*?\"<>|\x00-\x1f]")


def safe_filename(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", Path(value).name).strip()
    cleaned = _UNSAFE_FILENAME.sub("_", normalized).strip(" .")
    return cleaned[:180] or "unnamed"


class ArtifactStore:
    def __init__(self, task_root: Path) -> None:
        self.task_root = Path(task_root).resolve()

    def create_task_directory(self, task_id: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", task_id):
            raise ValueError("任务 ID 格式无效")
        root = (self.task_root / task_id).resolve()
        self._require_within(root, self.task_root)
        for child in ("uploads", "work", "output"):
            (root / child).mkdir(parents=True, exist_ok=True)
        return root

    def save_upload(self, task_id: str, filename: str, stream: BinaryIO) -> Path:
        root = self.create_task_directory(task_id)
        cleaned = safe_filename(filename)
        target = root / "uploads" / cleaned
        if target.exists():
            digest = hashlib.sha256(filename.encode("utf-8")).hexdigest()[:8]
            target = target.with_name(f"{target.stem}-{digest}{target.suffix}")
        self._require_within(target, root)
        with target.open("wb") as destination:
            shutil.copyfileobj(stream, destination)
        return target

    def make_zip(self, task_id: str, files: Sequence[Path]) -> Path:
        root = self.create_task_directory(task_id)
        target = root / "output" / f"{task_id}-reports.zip"
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for file_path in files:
                resolved = Path(file_path).resolve()
                self._require_within(resolved, root)
                if resolved.is_file() and resolved != target:
                    archive.write(resolved, resolved.relative_to(root))
        return target

    def output_directory(self, task_id: str) -> Path:
        return self.create_task_directory(task_id) / "output"

    def resolve_registered_path(self, path: str) -> Path:
        resolved = Path(path).resolve()
        self._require_within(resolved, self.task_root)
        if not resolved.is_file():
            raise FileNotFoundError(resolved)
        return resolved

    @staticmethod
    def _require_within(candidate: Path, root: Path) -> None:
        try:
            candidate.resolve().relative_to(root.resolve())
        except ValueError as exc:
            raise ValueError("文件路径超出任务目录") from exc
