"""Minimal file persistence (atomic replace). Swap for the app's DB.
Uses pickle: load only files this process wrote itself, never untrusted input."""
from __future__ import annotations
import os, tempfile

_KEYS = ("tasks", "status_table", "questions", "cards", "_q_seq", "_a_seq")


class FileStore:
    def __init__(self, path: str):
        self.path = path

    def save(self, board) -> None:
        import pickle
        d = os.path.dirname(os.path.abspath(self.path))
        fd, tmp = tempfile.mkstemp(dir=d)
        with os.fdopen(fd, "wb") as f:
            pickle.dump({k: getattr(board, k) for k in _KEYS}, f)
        os.replace(tmp, self.path)

    def load(self, board) -> None:
        import pickle
        if os.path.exists(self.path):
            with open(self.path, "rb") as f:
                for k, v in pickle.load(f).items():
                    setattr(board, k, v)
