"""Proje ana dizinindeki `notlar/` klasörü için modüler Markdown not deposu.

Özellikler:
- Özel kategoriler `notlar/<kategori-slug>/` alt klasörleri olarak saklanır;
  varsayılan `Genel` kategorisindeki notlar doğrudan `notlar/` altında yer alır.
- Her not YAML frontmatter (`id`, `title`, `category`, `tags`, `pinned`,
  `created_at`, `updated_at`) + temiz Markdown gövdesi olarak kaydedilir.
- Dışarıdan eklenen frontmatter'sız `.md` dosyaları da alt klasörleriyle birlikte okunur.
- Atomik yazım (`tmp` + `os.replace`), thread kilidi ve dizin dışına çıkma koruması sağlar.
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import shutil
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from app.backend.common.clock import Clock, SystemClock

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CATEGORY = "Genel"
CATEGORY_META_FILE = ".category.yaml"

_TR_CHAR_MAP = str.maketrans(
    {
        "ç": "c",
        "Ç": "c",
        "ğ": "g",
        "Ğ": "g",
        "ı": "i",
        "İ": "i",
        "I": "i",
        "ö": "o",
        "Ö": "o",
        "ş": "s",
        "Ş": "s",
        "ü": "u",
        "Ü": "u",
    }
)
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_MD_STRIP_RE = re.compile(r"[#*_`>\[\]]+")


def resolve_notes_dir(custom_dir: str | Path | None = None) -> Path:
    if custom_dir is not None:
        return Path(custom_dir).resolve()
    env_dir = (os.getenv("SMC_NOTES_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).resolve()
    return (PROJECT_ROOT / "notlar").resolve()


def slugify_text(text: str, fallback: str = "not") -> str:
    cleaned = text.translate(_TR_CHAR_MAP).lower().strip()
    slug = _SLUG_RE.sub("-", cleaned).strip("-")
    if not slug:
        return fallback
    return slug[:64].rstrip("-") or fallback


def normalize_tags(raw_tags: Any) -> list[str]:
    if not raw_tags:
        return []
    if isinstance(raw_tags, str):
        items = [p.strip() for p in raw_tags.split(",")]
    elif isinstance(raw_tags, (list, tuple, set)):
        items = [str(x).strip() for x in raw_tags]
    else:
        return []

    seen: set[str] = set()
    cleaned: list[str] = []
    for item in items:
        tag = re.sub(r"\s+", " ", item).strip().lstrip("#").strip()
        if not tag or len(tag) > 40:
            continue
        key = tag.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(tag)
    return cleaned[:20]


def normalize_category_name(category: str | None) -> str:
    if not category:
        return DEFAULT_CATEGORY
    cleaned = re.sub(r"\s+", " ", category).strip()
    if not cleaned or cleaned.lower() == DEFAULT_CATEGORY.lower():
        return DEFAULT_CATEGORY
    if len(cleaned) > 60:
        raise ValueError("Kategori adı en fazla 60 karakter olabilir.")
    if "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        raise ValueError("Kategori adında geçersiz karakter bulunuyor.")
    return cleaned


def _make_preview(content: str, max_len: int = 140) -> str:
    lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
    if not lines:
        return ""
    joined = " ".join(lines[:3])
    plain = _MD_STRIP_RE.sub("", joined)
    plain = re.sub(r"\s+", " ", plain).strip()
    if len(plain) <= max_len:
        return plain
    return plain[: max_len - 1].rstrip() + "…"


def _to_iso_utc(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class NoteRecord:
    id: str
    title: str
    content: str
    file_name: str
    relative_path: str
    category: str = DEFAULT_CATEGORY
    tags: list[str] = field(default_factory=list)
    pinned: bool = False
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "content": self.content,
            "file_name": self.file_name,
            "relative_path": self.relative_path,
            "category": self.category,
            "tags": list(self.tags),
            "pinned": self.pinned,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "preview": _make_preview(self.content),
        }


class StrategyNotesStore:
    """`notlar/` klasörü ve özel kategori alt klasörlerini yöneten atomik depo."""

    def __init__(
        self,
        notes_dir: str | Path | None = None,
        clock: Clock | None = None,
    ) -> None:
        self.notes_dir: Path = resolve_notes_dir(notes_dir)
        self.clock: Clock = clock or SystemClock()
        self._lock = threading.Lock()
        self.notes_dir.mkdir(parents=True, exist_ok=True)

    def _ensure_inside_root(self, path: Path, require_md: bool = True) -> Path:
        root = self.notes_dir.resolve()
        resolved = path.resolve()
        try:
            resolved.relative_to(root)
        except ValueError as exc:
            raise ValueError("Geçersiz not dosya yolu.") from exc
        if resolved == root:
            raise ValueError("Geçersiz not dosya yolu.")
        if require_md and resolved.suffix.lower() != ".md":
            raise ValueError("Yalnızca .md dosyalarına izin verilir.")
        return resolved

    def _read_folder_category_name(self, folder: Path) -> str:
        meta_path = folder / CATEGORY_META_FILE
        if meta_path.is_file():
            try:
                loaded = yaml.safe_load(meta_path.read_text(encoding="utf-8", errors="replace"))
                if isinstance(loaded, dict) and str(loaded.get("name") or "").strip():
                    return str(loaded["name"]).strip()
            except Exception as exc:
                logger.warning("Kategori meta okunamadı (%s): %s", meta_path, exc)
        return folder.name.replace("-", " ").replace("_", " ").strip().title() or DEFAULT_CATEGORY

    def _category_dir_for(self, category_name: str, create: bool = False) -> Path:
        norm = normalize_category_name(category_name)
        if norm == DEFAULT_CATEGORY:
            self.notes_dir.mkdir(parents=True, exist_ok=True)
            return self.notes_dir

        slug = slugify_text(norm, fallback="kategori")
        target = self._ensure_inside_root(self.notes_dir / slug, require_md=False)
        if create:
            target.mkdir(parents=True, exist_ok=True)
            meta_path = target / CATEGORY_META_FILE
            meta_yaml = yaml.safe_dump(
                {"name": norm, "slug": slug},
                allow_unicode=True,
                sort_keys=False,
            )
            tmp = target / f".{CATEGORY_META_FILE}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
            try:
                with tmp.open("w", encoding="utf-8", newline="\n") as fh:
                    fh.write(meta_yaml)
                os.replace(tmp, meta_path)
            finally:
                if tmp.exists():
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
        return target

    def _iter_category_dirs(self) -> list[Path]:
        if not self.notes_dir.exists():
            return []
        return sorted(
            p
            for p in self.notes_dir.iterdir()
            if p.is_dir() and not p.name.startswith(".")
        )

    def _iter_md_files(self) -> list[Path]:
        if not self.notes_dir.exists():
            return []
        found: list[Path] = []
        for path in self.notes_dir.rglob("*.md"):
            if not path.is_file():
                continue
            rel_parts = path.relative_to(self.notes_dir).parts
            if any(part.startswith(".") for part in rel_parts):
                continue
            found.append(path)
        return sorted(found)

    def _parse_markdown_file(self, path: Path) -> NoteRecord:
        raw = path.read_text(encoding="utf-8", errors="replace")
        stat = path.stat()
        mtime_iso = _to_iso_utc(datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc))
        ctime_iso = _to_iso_utc(datetime.fromtimestamp(stat.st_ctime, tz=timezone.utc))

        meta: dict[str, Any] = {}
        body = raw
        match = _FRONTMATTER_RE.match(raw)
        if match:
            yaml_block = match.group(1)
            body = raw[match.end() :]
            try:
                loaded = yaml.safe_load(yaml_block)
                if isinstance(loaded, dict):
                    meta = loaded
            except Exception as exc:
                logger.warning("Frontmatter okunamadı (%s): %s", path.name, exc)

        body = body.lstrip("\r\n")
        rel = path.resolve().relative_to(self.notes_dir.resolve())
        rel_posix = f"notlar/{rel.as_posix()}"

        # Klasörden kategori çıkarımı
        inferred_category = DEFAULT_CATEGORY
        if len(rel.parts) >= 2:
            folder = self.notes_dir / rel.parts[0]
            inferred_category = self._read_folder_category_name(folder)

        meta_cat = str(meta.get("category") or "").strip()
        try:
            category = normalize_category_name(meta_cat) if meta_cat else inferred_category
        except ValueError:
            category = inferred_category

        note_id = str(meta.get("id") or "").strip() or rel.with_suffix("").as_posix().replace("/", "__")
        title = str(meta.get("title") or "").strip()
        if not title:
            for line in body.splitlines():
                stripped = line.strip()
                if stripped.startswith("# "):
                    title = stripped[2:].strip()
                    break
        if not title:
            title = path.stem.replace("-", " ").replace("_", " ").strip().title() or "Başlıksız Not"

        tags = normalize_tags(meta.get("tags"))
        pinned = bool(meta.get("pinned", False))
        created_at = str(meta.get("created_at") or "").strip() or ctime_iso
        updated_at = str(meta.get("updated_at") or "").strip() or mtime_iso

        return NoteRecord(
            id=note_id,
            title=title,
            content=body,
            file_name=path.name,
            relative_path=rel_posix,
            category=category,
            tags=tags,
            pinned=pinned,
            created_at=created_at,
            updated_at=updated_at,
        )

    def _serialize_note(self, record: NoteRecord) -> str:
        frontmatter: dict[str, Any] = {
            "id": record.id,
            "title": record.title,
            "category": record.category,
            "tags": list(record.tags),
            "pinned": bool(record.pinned),
            "created_at": record.created_at,
            "updated_at": record.updated_at,
        }
        yaml_text = yaml.safe_dump(
            frontmatter,
            allow_unicode=True,
            sort_keys=False,
            default_flow_style=False,
        ).strip()
        body = record.content.replace("\r\n", "\n").rstrip()
        if body:
            return f"---\n{yaml_text}\n---\n\n{body}\n"
        return f"---\n{yaml_text}\n---\n"

    def _write_atomic(self, target_path: Path, text: str) -> None:
        safe_path = self._ensure_inside_root(target_path, require_md=True)
        safe_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_name = f".{safe_path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
        tmp_path = safe_path.parent / tmp_name
        try:
            with tmp_path.open("w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
            os.replace(tmp_path, safe_path)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    def _find_unlocked(self, note_id: str) -> tuple[Path, NoteRecord] | None:
        target = note_id.strip()
        if not target:
            return None
        for path in self._iter_md_files():
            try:
                rec = self._parse_markdown_file(path)
            except Exception as exc:
                logger.warning("Not dosyası okunamadı (%s): %s", path.name, exc)
                continue
            if rec.id == target or path.stem == target or rec.relative_path == target:
                return path, rec
        return None

    def _unique_file_path(self, target_dir: Path, title_or_stem: str) -> Path:
        base = slugify_text(title_or_stem, fallback="not")
        candidate = target_dir / f"{base}.md"
        idx = 2
        while candidate.exists():
            candidate = target_dir / f"{base}-{idx}.md"
            idx += 1
        return self._ensure_inside_root(candidate, require_md=True)

    def _all_notes_unlocked(self) -> list[NoteRecord]:
        records: list[NoteRecord] = []
        for path in self._iter_md_files():
            try:
                records.append(self._parse_markdown_file(path))
            except Exception as exc:
                logger.warning("Not dosyası atlandı (%s): %s", path.name, exc)
        return records

    def list_notes(
        self,
        category: str | None = None,
        tags: list[str] | None = None,
        query: str | None = None,
        pinned_only: bool = False,
        sort_by: str = "updated_at",
    ) -> list[NoteRecord]:
        with self._lock:
            records = self._all_notes_unlocked()

        if category and category.strip() and category.strip().upper() != "ALL":
            cat_lower = category.strip().lower()
            records = [r for r in records if r.category.lower() == cat_lower]

        if tags:
            wanted = {t.strip().lower() for t in tags if t.strip()}
            if wanted:
                records = [
                    r
                    for r in records
                    if wanted.issubset({t.lower() for t in r.tags})
                ]

        if pinned_only:
            records = [r for r in records if r.pinned]

        if query and query.strip():
            q = query.strip().lower()
            records = [
                r
                for r in records
                if (
                    q in r.title.lower()
                    or q in r.content.lower()
                    or q in r.category.lower()
                    or q in r.file_name.lower()
                    or any(q in t.lower() for t in r.tags)
                )
            ]

        def _sort_group(items: list[NoteRecord]) -> list[NoteRecord]:
            if sort_by == "created_at":
                return sorted(items, key=lambda r: (r.created_at or "", r.title.lower()), reverse=True)
            if sort_by == "title":
                return sorted(items, key=lambda r: r.title.lower())
            return sorted(items, key=lambda r: (r.updated_at or "", r.title.lower()), reverse=True)

        pinned = _sort_group([r for r in records if r.pinned])
        regular = _sort_group([r for r in records if not r.pinned])
        return pinned + regular

    def list_categories(self) -> list[dict[str, Any]]:
        with self._lock:
            records = self._all_notes_unlocked()
            cat_map: dict[str, dict[str, Any]] = {
                DEFAULT_CATEGORY.lower(): {
                    "name": DEFAULT_CATEGORY,
                    "slug": "",
                    "count": 0,
                    "is_default": True,
                }
            }

            for folder in self._iter_category_dirs():
                name = self._read_folder_category_name(folder)
                key = name.lower()
                if key not in cat_map:
                    cat_map[key] = {
                        "name": name,
                        "slug": folder.name,
                        "count": 0,
                        "is_default": False,
                    }

            for rec in records:
                key = rec.category.lower()
                if key not in cat_map:
                    cat_map[key] = {
                        "name": rec.category,
                        "slug": slugify_text(rec.category, fallback="kategori"),
                        "count": 0,
                        "is_default": key == DEFAULT_CATEGORY.lower(),
                    }
                cat_map[key]["count"] += 1

            default_item = cat_map.pop(DEFAULT_CATEGORY.lower())
            others = sorted(cat_map.values(), key=lambda c: c["name"].lower())
            return [default_item, *others]

    def list_tags(self) -> list[dict[str, Any]]:
        with self._lock:
            records = self._all_notes_unlocked()
        counts: dict[str, dict[str, Any]] = {}
        for rec in records:
            for t in rec.tags:
                key = t.lower()
                if key not in counts:
                    counts[key] = {"name": t, "count": 0}
                counts[key]["count"] += 1
        return sorted(counts.values(), key=lambda x: (-x["count"], x["name"].lower()))

    def create_category(self, name: str) -> dict[str, Any]:
        norm = normalize_category_name(name)
        if norm == DEFAULT_CATEGORY:
            raise ValueError(f'"{DEFAULT_CATEGORY}" zaten varsayılan kategoridir.')
        slug = slugify_text(norm, fallback="kategori")
        with self._lock:
            folder = self._category_dir_for(norm, create=True)
            return {
                "name": self._read_folder_category_name(folder),
                "slug": slug,
                "count": len(list(folder.glob("*.md"))),
                "is_default": False,
            }

    def delete_category(self, name: str) -> dict[str, Any]:
        norm = normalize_category_name(name)
        if norm == DEFAULT_CATEGORY:
            raise ValueError(f'Varsayılan "{DEFAULT_CATEGORY}" kategorisi silinemez.')
        slug = slugify_text(norm, fallback="kategori")

        with self._lock:
            target_folder = self._ensure_inside_root(self.notes_dir / slug, require_md=False)
            moved = 0
            # Kategori içindeki veya bu kategoriye ait tüm notları Genel'e taşı
            for path in self._iter_md_files():
                try:
                    rec = self._parse_markdown_file(path)
                except Exception:
                    continue
                in_folder = path.resolve().parent == target_folder
                if in_folder or rec.category.lower() == norm.lower():
                    dest = path if path.resolve().parent == self.notes_dir.resolve() else self._unique_file_path(self.notes_dir, path.stem)
                    rel = dest.resolve().relative_to(self.notes_dir.resolve())
                    updated = NoteRecord(
                        id=rec.id,
                        title=rec.title,
                        content=rec.content,
                        file_name=dest.name,
                        relative_path=f"notlar/{rel.as_posix()}",
                        category=DEFAULT_CATEGORY,
                        tags=rec.tags,
                        pinned=rec.pinned,
                        created_at=rec.created_at,
                        updated_at=_to_iso_utc(self.clock.now()),
                    )
                    self._write_atomic(dest, self._serialize_note(updated))
                    if dest.resolve() != path.resolve() and path.exists():
                        path.unlink()
                    moved += 1

            if target_folder.exists() and target_folder.is_dir():
                shutil.rmtree(target_folder)

            return {"deleted": norm, "slug": slug, "moved_notes": moved}

    def get_note(self, note_id: str) -> NoteRecord | None:
        with self._lock:
            found = self._find_unlocked(note_id)
            return found[1] if found else None

    def create_note(
        self,
        title: str,
        content: str = "",
        category: str | None = None,
        tags: list[str] | None = None,
        pinned: bool = False,
    ) -> NoteRecord:
        clean_title = title.strip()
        if not clean_title:
            raise ValueError("Not başlığı boş olamaz.")
        if len(clean_title) > 160:
            raise ValueError("Not başlığı en fazla 160 karakter olabilir.")

        clean_cat = normalize_category_name(category)
        clean_tags = normalize_tags(tags)
        now = self.clock.now()
        now_iso = _to_iso_utc(now)
        stamp = now.astimezone(timezone.utc).strftime("%Y%m%d%H%M%S")
        note_id = f"note_{stamp}_{secrets.token_hex(3)}"

        with self._lock:
            target_dir = self._category_dir_for(clean_cat, create=(clean_cat != DEFAULT_CATEGORY))
            target_path = self._unique_file_path(target_dir, clean_title)
            rel = target_path.resolve().relative_to(self.notes_dir.resolve())
            record = NoteRecord(
                id=note_id,
                title=clean_title,
                content=content.replace("\r\n", "\n"),
                file_name=target_path.name,
                relative_path=f"notlar/{rel.as_posix()}",
                category=clean_cat,
                tags=clean_tags,
                pinned=bool(pinned),
                created_at=now_iso,
                updated_at=now_iso,
            )
            self._write_atomic(target_path, self._serialize_note(record))
            return record

    def update_note(
        self,
        note_id: str,
        title: str,
        content: str,
        category: str | None = None,
        tags: list[str] | None = None,
        pinned: bool | None = None,
    ) -> NoteRecord:
        clean_title = title.strip()
        if not clean_title:
            raise ValueError("Not başlığı boş olamaz.")
        if len(clean_title) > 160:
            raise ValueError("Not başlığı en fazla 160 karakter olabilir.")

        now_iso = _to_iso_utc(self.clock.now())

        with self._lock:
            found = self._find_unlocked(note_id)
            if found is None:
                raise KeyError(f"Not bulunamadı: {note_id}")
            old_path, existing = found
            clean_cat = (
                normalize_category_name(category)
                if category is not None
                else existing.category
            )
            clean_tags = existing.tags if tags is None else normalize_tags(tags)

            target_dir = self._category_dir_for(clean_cat, create=(clean_cat != DEFAULT_CATEGORY))
            if old_path.resolve().parent == target_dir.resolve():
                dest_path = old_path
            else:
                candidate = target_dir / old_path.name
                dest_path = (
                    self._ensure_inside_root(candidate, require_md=True)
                    if not candidate.exists()
                    else self._unique_file_path(target_dir, old_path.stem)
                )

            rel = dest_path.resolve().relative_to(self.notes_dir.resolve())
            updated = NoteRecord(
                id=existing.id,
                title=clean_title,
                content=content.replace("\r\n", "\n"),
                file_name=dest_path.name,
                relative_path=f"notlar/{rel.as_posix()}",
                category=clean_cat,
                tags=clean_tags,
                pinned=existing.pinned if pinned is None else bool(pinned),
                created_at=existing.created_at or now_iso,
                updated_at=now_iso,
            )
            self._write_atomic(dest_path, self._serialize_note(updated))
            if dest_path.resolve() != old_path.resolve() and old_path.exists():
                old_path.unlink()
            return updated

    def delete_note(self, note_id: str) -> NoteRecord:
        with self._lock:
            found = self._find_unlocked(note_id)
            if found is None:
                raise KeyError(f"Not bulunamadı: {note_id}")
            path, existing = found
            safe_path = self._ensure_inside_root(path, require_md=True)
            safe_path.unlink()
            return existing
