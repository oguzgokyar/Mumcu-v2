"""Notlar (`notlar/`) deposu: özel kategori klasörleri, etiketleme, zaman damgaları, filtreleme ve REST API testleri."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.backend.common.clock import SimClock
from app.backend.engine.notes_store import (
    DEFAULT_CATEGORY,
    StrategyNotesStore,
    normalize_tags,
    slugify_text,
)
from app.backend.main import create_app


def test_slugify_and_tag_normalization() -> None:
    assert slugify_text("Piyasa Analizi — Güçlü Şablon!") == "piyasa-analizi-guclu-sablon"
    assert slugify_text("   ???   ") == "not"
    assert normalize_tags(["#XAUUSD", "xauusd", "  fvg ", "", "Londra Seansı"]) == [
        "XAUUSD",
        "fvg",
        "Londra Seansı",
    ]


def test_custom_categories_subfolders_move_and_delete(tmp_path: Path) -> None:
    clock = SimClock(datetime(2026, 12, 17, 18, 0, tzinfo=timezone.utc))
    notes_dir = tmp_path / "notlar"
    store = StrategyNotesStore(notes_dir=notes_dir, clock=clock)

    # Özel kategori oluştur -> alt klasör oluşmalı
    cat = store.create_category("Piyasa Analizi")
    assert cat["name"] == "Piyasa Analizi"
    assert cat["slug"] == "piyasa-analizi"
    assert (notes_dir / "piyasa-analizi").is_dir()

    # Kategori içinde not oluştur
    n1 = store.create_note(
        title="Altın Seans Gözlemi",
        content="NY açılışında yüksek hacim.",
        category="Piyasa Analizi",
        tags=["xauusd", "ny"],
    )
    assert n1.relative_path == "notlar/piyasa-analizi/altin-seans-gozlemi.md"
    assert (notes_dir / "piyasa-analizi" / "altin-seans-gozlemi.md").exists()

    # Notu başka bir özel kategoriye taşı -> eski dosya silinip yeni alt klasöre geçmeli
    clock.set(clock.now() + timedelta(minutes=15))
    moved = store.update_note(
        n1.id,
        title="Altın Seans Gözlemi v2",
        content="Güncel gözlem.",
        category="Psikoloji",
        tags=["xauusd", "disiplin"],
        pinned=True,
    )
    assert moved.category == "Psikoloji"
    assert moved.relative_path == "notlar/psikoloji/altin-seans-gozlemi.md"
    assert moved.created_at != moved.updated_at
    assert (notes_dir / "psikoloji" / "altin-seans-gozlemi.md").exists()
    assert not (notes_dir / "piyasa-analizi" / "altin-seans-gozlemi.md").exists()

    # Kategoriyi sil -> içindeki not Genel'e (notlar/ köküne) taşınmalı
    del_res = store.delete_category("Psikoloji")
    assert del_res["moved_notes"] == 1
    assert not (notes_dir / "psikoloji").exists()
    reloaded = store.get_note(n1.id)
    assert reloaded is not None
    assert reloaded.category == DEFAULT_CATEGORY
    assert reloaded.relative_path == "notlar/altin-seans-gozlemi.md"

    # Varsayılan Genel kategorisi silinemez
    with pytest.raises(ValueError):
        store.delete_category(DEFAULT_CATEGORY)


def test_filtering_sorting_plain_md_and_path_safety(tmp_path: Path) -> None:
    clock = SimClock(datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc))
    notes_dir = tmp_path / "notlar"
    store = StrategyNotesStore(notes_dir=notes_dir, clock=clock)

    n1 = store.create_note(
        title="Beta Notu",
        content="İlk içerik",
        category="Genel",
        tags=["xauusd", "fvg"],
    )
    clock.set(clock.now() + timedelta(hours=1))
    n2 = store.create_note(
        title="Alfa Notu",
        content="İkinci içerik",
        category="İncelemeler",
        tags=["eurusd", "fvg"],
        pinned=True,
    )
    clock.set(clock.now() + timedelta(hours=1))
    # n1'i daha sonra düzenle -> updated_at n2'den yeni ama n2 pinned olduğu için üstte kalır
    store.update_note(n1.id, title="Beta Notu", content="Güncellendi", tags=["xauusd", "fvg"])

    # Dışarıdan elle bırakılan frontmatter'sız .md dosyası
    manual_dir = notes_dir / "haftalik-ozet"
    manual_dir.mkdir(parents=True, exist_ok=True)
    (manual_dir / "rapor.md").write_text("# Haftalık Rapor\n\nÖzet.\n", encoding="utf-8")

    # Kategori filtresi
    by_cat = store.list_notes(category="İncelemeler")
    assert [x.id for x in by_cat] == [n2.id]

    # Etiket filtresi (çoklu AND)
    assert len(store.list_notes(tags=["fvg"])) == 2
    assert [x.id for x in store.list_notes(tags=["fvg", "xauusd"])] == [n1.id]

    # Sadece sabitlenenler
    assert [x.id for x in store.list_notes(pinned_only=True)] == [n2.id]

    # Metin arama (etiket ve içerik dahil)
    assert [x.id for x in store.list_notes(query="eurusd")] == [n2.id]
    assert any(x.title == "Haftalık Rapor" for x in store.list_notes(query="Haftalık"))

    # Etiket sayaçları
    tag_map = {t["name"].lower(): t["count"] for t in store.list_tags()}
    assert tag_map["fvg"] == 2
    assert tag_map["xauusd"] == 1

    # Path traversal koruması
    with pytest.raises(ValueError):
        store._ensure_inside_root(tmp_path / "disari.md")
    with pytest.raises(ValueError):
        store._ensure_inside_root(notes_dir / "not.txt", require_md=True)


def test_notes_rest_api_crud_categories_and_filters(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SMC_DISABLE_BACKGROUND", "1")
    monkeypatch.setenv("SMC_SQLITE_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("SMC_NOTES_DIR", str(tmp_path / "notlar"))

    app = create_app()
    with TestClient(app) as client:
        # Kategori oluştur
        r_cat = client.post("/api/v1/notes/categories", json={"name": "Strateji Fikirleri"})
        assert r_cat.status_code == 200
        assert any(c["name"] == "Strateji Fikirleri" for c in r_cat.json()["categories"])

        # Not oluştur
        r_create = client.post(
            "/api/v1/notes",
            json={
                "title": "FVG Retest Kontrol Listesi",
                "content": "- Trend yönü\n- Sweep teyidi",
                "category": "Strateji Fikirleri",
                "tags": ["fvg", "xauusd"],
                "pinned": True,
            },
        )
        assert r_create.status_code == 200
        created = r_create.json()["note"]
        assert created["category"] == "Strateji Fikirleri"
        assert created["tags"] == ["fvg", "xauusd"]
        assert created["created_at"]
        assert created["updated_at"]
        assert (tmp_path / "notlar" / "strateji-fikirleri" / created["file_name"]).exists()

        # Filtreli listeleme
        r_flt = client.get("/api/v1/notes", params={"category": "Strateji Fikirleri", "tag": "fvg"})
        assert r_flt.status_code == 200
        assert r_flt.json()["count"] == 1

        # Güncelleme
        r_upd = client.put(
            f"/api/v1/notes/{created['id']}",
            json={
                "title": "FVG Retest Kontrol Listesi v2",
                "content": "Güncel kurallar",
                "category": "Strateji Fikirleri",
                "tags": ["fvg", "londra"],
                "pinned": False,
            },
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["note"]["tags"] == ["fvg", "londra"]

        # Kategori sil -> not Genel'e taşınmalı
        r_del_cat = client.delete("/api/v1/notes/categories/Strateji%20Fikirleri")
        assert r_del_cat.status_code == 200
        assert r_del_cat.json()["moved_notes"] == 1
        assert r_del_cat.json()["notes"][0]["category"] == "Genel"

        # Notu sil
        r_del = client.delete(f"/api/v1/notes/{created['id']}")
        assert r_del.status_code == 200
        assert r_del.json()["count"] == 0
        assert client.get(f"/api/v1/notes/{created['id']}").status_code == 404
