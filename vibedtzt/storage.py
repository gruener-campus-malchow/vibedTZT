"""Ablage auf dem Server: Audio-Pool, Sessions und Konfiguration.

Verzeichnisstruktur (Standard ./data)::

    data/config.json        Passwort-Hash, Schlüssel, aktive Session
    data/pool/...           gemeinsamer Audio-Pool aller Sessions (mit Unterordnern)
    data/sessions/<id>.json eine Datei pro Session
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
from pathlib import Path

from .models import Session

AUDIO_EXTENSIONS = {".wav", ".flac", ".ogg", ".oga", ".mp3", ".aif", ".aiff"}
VIDEO_EXTENSIONS = {".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".mpg", ".mpeg"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
MEDIA_EXTENSIONS = AUDIO_EXTENSIONS | VIDEO_EXTENSIONS | IMAGE_EXTENSIONS
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._ äöüÄÖÜß()+-]+")


def _safe_segment(seg: str) -> str:
    seg = _SAFE_NAME.sub("_", seg).strip(" .")
    if not seg:
        raise ValueError("Ungültiger Name")
    return seg


def safe_relpath(name: str, *, audio: bool = True) -> str:
    """Bereinigt einen relativen Pfad im Pool, z. B. "Akt 1/Szene 2/donner.wav".

    Unterordner bleiben erhalten; "..", absolute Pfade und Sonderzeichen werden
    entfernt bzw. ersetzt, so dass der Pfad immer innerhalb des Pools liegt.
    """
    parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".", "..")]
    if not parts:
        raise ValueError("Ungültiger Dateiname")
    if len(parts) > 10:
        raise ValueError("Zu tief verschachtelt (max. 10 Ebenen)")
    parts = [_safe_segment(p) for p in parts]
    if audio and Path(parts[-1]).suffix.lower() not in MEDIA_EXTENSIONS:
        raise ValueError(f"Nicht unterstütztes Format. Erlaubt: {', '.join(sorted(MEDIA_EXTENSIONS))}")
    return "/".join(parts)


def safe_filename(name: str) -> str:
    """Nur der Dateiname ohne Ordner (für Kompatibilität)."""
    return safe_relpath(Path(name.replace("\\", "/")).name)


def is_audio(name: str) -> bool:
    return Path(name).suffix.lower() in AUDIO_EXTENSIONS


def is_video(name: str) -> bool:
    return Path(name).suffix.lower() in VIDEO_EXTENSIONS


def is_image(name: str) -> bool:
    return Path(name).suffix.lower() in IMAGE_EXTENSIONS


def is_media(name: str) -> bool:
    return Path(name).suffix.lower() in MEDIA_EXTENSIONS


def media_kind(name: str) -> str:
    return "video" if is_video(name) else "image" if is_image(name) else "audio"


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


class Storage:
    def __init__(self, root: str | Path = "data"):
        self.root = Path(root)
        self.pool_dir = self.root / "pool"
        self.sessions_dir = self.root / "sessions"
        self.config_path = self.root / "config.json"
        self._lock = threading.Lock()
        self.pool_dir.mkdir(parents=True, exist_ok=True)
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self.config = self._load_config()

    # -------------------------------------------------------------- Config

    def _load_config(self) -> dict:
        if self.config_path.exists():
            cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
        else:
            cfg = {}
        changed = False
        if "secret" not in cfg:
            cfg["secret"] = secrets.token_hex(32)
            changed = True
        if changed:
            self._save_config(cfg)
        return cfg

    def _save_config(self, cfg: dict) -> None:
        _atomic_write(self.config_path, json.dumps(cfg, indent=2))

    def update_config(self, **values) -> None:
        with self._lock:
            self.config.update(values)
            self._save_config(self.config)

    # ------------------------------------------------------------ Passwort

    def set_password(self, password: str) -> None:
        if len(password) < 4:
            raise ValueError("Passwort zu kurz (mindestens 4 Zeichen)")
        salt = secrets.token_bytes(16)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200_000)
        self.update_config(password={"salt": salt.hex(), "hash": digest.hex()})

    def has_password(self) -> bool:
        return "password" in self.config

    def check_password(self, password: str) -> bool:
        pw = self.config.get("password")
        if not pw:
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(pw["salt"]), 200_000)
        return hmac.compare_digest(digest.hex(), pw["hash"])

    # ---------------------------------------------------------------- Pool

    def _inside_pool(self, path: Path) -> Path:
        root = self.pool_dir.resolve()
        path = path.resolve()
        if path != root and root not in path.parents:
            raise ValueError("Ungültiger Pfad")
        return path

    def pool_path(self, name: str) -> Path:
        """Absoluter Pfad einer Pool-Datei (name relativ, mit "/" getrennt)."""
        return self._inside_pool(self.pool_dir / safe_relpath(name))

    def folder_path(self, name: str) -> Path:
        return self._inside_pool(self.pool_dir / safe_relpath(name, audio=False))

    def list_pool(self) -> list[dict]:
        out = []
        for p in self.pool_dir.rglob("*"):
            if p.is_file() and is_media(p.name) and not p.name.endswith((".part", ".tmp")):
                rel = p.relative_to(self.pool_dir).as_posix()
                out.append({"name": rel, "size": p.stat().st_size, "kind": media_kind(p.name)})
        return sorted(out, key=lambda f: [s.lower() for s in f["name"].split("/")])

    def save_pool_file(self, name: str, data: bytes) -> str:
        path = self.pool_path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".part")
        tmp.write_bytes(data)
        os.replace(tmp, path)
        return path.relative_to(self.pool_dir.resolve()).as_posix()

    def _prune_empty_dirs(self, start: Path) -> None:
        root = self.pool_dir.resolve()
        d = start
        while d != root and root in d.parents:
            try:
                d.rmdir()  # nur wenn leer
            except OSError:
                break
            d = d.parent

    def delete_pool_file(self, name: str) -> None:
        path = self.pool_path(name)
        path.unlink(missing_ok=True)
        self._prune_empty_dirs(path.parent)

    def delete_pool_folder(self, name: str) -> list[str]:
        """Löscht einen Ordner samt Inhalt. Gibt die gelöschten Dateien zurück."""
        import shutil

        path = self.folder_path(name)
        if not path.is_dir():
            raise FileNotFoundError(name)
        files = self.files_in_folder(name)
        shutil.rmtree(path)
        self._prune_empty_dirs(path.parent)
        return files

    def files_in_folder(self, name: str) -> list[str]:
        prefix = safe_relpath(name, audio=False) + "/"
        return [f["name"] for f in self.list_pool() if f["name"].startswith(prefix)]

    def sessions_using(self, *names: str) -> list[str]:
        wanted = set(names)
        return [s.name for s in self.list_sessions_full() if wanted & s.files()]

    # ------------------------------------------------------------ Sessions

    def _session_path(self, session_id: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", session_id):
            raise ValueError("Ungültige Session-ID")
        return self.sessions_dir / f"{session_id}.json"

    def list_sessions_full(self) -> list[Session]:
        out = []
        for p in sorted(self.sessions_dir.glob("*.json")):
            try:
                out.append(Session.model_validate_json(p.read_text(encoding="utf-8")))
            except ValueError:
                continue
        return sorted(out, key=lambda s: s.name.lower())

    def list_sessions(self) -> list[dict]:
        return [{"id": s.id, "name": s.name} for s in self.list_sessions_full()]

    def get_session(self, session_id: str) -> Session | None:
        path = self._session_path(session_id)
        if not path.exists():
            return None
        return Session.model_validate_json(path.read_text(encoding="utf-8"))

    def save_session(self, session: Session) -> Session:
        with self._lock:
            _atomic_write(self._session_path(session.id), session.model_dump_json(indent=2))
        return session

    def delete_session(self, session_id: str) -> None:
        self._session_path(session_id).unlink(missing_ok=True)
        if self.config.get("active_session") == session_id:
            self.update_config(active_session=None)
