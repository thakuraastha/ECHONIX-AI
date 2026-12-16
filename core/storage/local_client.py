from pathlib import Path

from core.storage.base import BaseStorage


class LocalStorage(BaseStorage):
    """
    Local filesystem storage. Files are stored under base_path and served
    by the gateway at /storage/{key}.
    """

    def __init__(self, base_path: str | Path) -> None:
        self.base = Path(base_path).resolve()
        self.base.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        # Guard against path traversal
        target = (self.base / key).resolve()
        if not str(target).startswith(str(self.base)):
            raise ValueError(f"Invalid storage key: {key!r}")
        return target

    def upload(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return key

    def download(self, key: str) -> bytes:
        p = self._path(key)
        if not p.exists():
            raise KeyError(f"Key not found: {key}")
        return p.read_bytes()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def get_url(self, key: str, expires_seconds: int = 3600) -> str:
        # Gateway mounts local storage at /storage — URL is relative so it works on any host
        return f"/storage/{key}"

    def delete_prefix(self, prefix: str) -> int:
        """Delete every file under ``prefix``; returns the number of files removed."""
        import shutil
        root = self._path(prefix)
        if root == self.base:
            raise ValueError("refusing to delete the storage root")
        if not root.exists():
            return 0
        count = sum(1 for p in root.rglob("*") if p.is_file()) if root.is_dir() else 1
        shutil.rmtree(root) if root.is_dir() else root.unlink()
        return count

    def append(self, key: str, data: bytes) -> int:
        """Append bytes (resumable uploads); returns the new size."""
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "ab") as handle:
            handle.write(data)
        return p.stat().st_size

    def size(self, key: str) -> int:
        p = self._path(key)
        return p.stat().st_size if p.exists() else 0

    def local_path(self, key: str):
        return self._path(key)

    def exists(self, key: str) -> bool:
        return self._path(key).exists()
