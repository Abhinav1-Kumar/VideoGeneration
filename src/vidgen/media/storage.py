"""Media storage. Binary files live outside the database; MediaFile rows point at them."""

from __future__ import annotations

import hashlib
import shutil
import uuid
from pathlib import Path
from typing import Protocol

from sqlalchemy.orm import Session

from vidgen.domain import MediaFile

_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "video/mp4": ".mp4",
    "application/json": ".json",
    "application/x-mock-video+json": ".mockvideo.json",
}


class MediaStore(Protocol):
    def put_file(self, src: Path, key: str) -> str:
        """Copy or move `src` into storage under `key`; return a storage URI."""

    def local_path(self, storage_uri: str) -> Path:
        """A local filesystem path for reading the object (download first for remote stores)."""


class LocalMediaStore:
    scheme = "local://"

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def put_file(self, src: Path, key: str) -> str:
        dest = self.root / key
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), dest)
        return self.scheme + key

    def local_path(self, storage_uri: str) -> Path:
        if not storage_uri.startswith(self.scheme):
            raise ValueError(f"not a local storage URI: {storage_uri}")
        path = (self.root / storage_uri[len(self.scheme):]).resolve()
        if self.root not in path.parents:
            raise ValueError("path escapes media root")
        return path

    def scratch_dir(self) -> Path:
        path = self.root / "_scratch"
        path.mkdir(parents=True, exist_ok=True)
        return path


class MediaService:
    """Imports files into the store and records MediaFile rows."""

    def __init__(self, store: LocalMediaStore):
        self.store = store

    def import_file(
        self,
        session: Session,
        src: Path,
        *,
        project_id: uuid.UUID,
        mime_type: str,
        category: str,
        width: int | None = None,
        height: int | None = None,
        duration_s: float | None = None,
        fps: int | None = None,
        has_audio: bool = False,
    ) -> MediaFile:
        src = Path(src)
        data_hash = _sha256(src)
        size = src.stat().st_size
        media_id = uuid.uuid4()
        key = f"{project_id}/{category}/{media_id}{_EXT.get(mime_type, src.suffix)}"
        uri = self.store.put_file(src, key)
        media = MediaFile(
            id=media_id, project_id=project_id, storage_uri=uri, mime_type=mime_type, size_bytes=size,
            checksum_sha256=data_hash, width=width, height=height, duration_s=duration_s, fps=fps,
            has_audio=has_audio,
        )
        session.add(media)
        session.flush()  # insert now: callers immediately reference media.id from other rows
        return media

    def local_path(self, media: MediaFile) -> Path:
        return self.store.local_path(media.storage_uri)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
