"""Strateji notları (`notlar/*.md`), özel kategoriler ve etiketleme API uç noktaları."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.backend.api.routers._shared import _ctx

router = APIRouter(prefix="/notes", tags=["notes"])


class NoteCreateBody(BaseModel):
    title: str = Field(..., min_length=1, max_length=160)
    content: str = ""
    category: str | None = None
    tags: list[str] = Field(default_factory=list)
    pinned: bool = False


class NoteUpdateBody(BaseModel):
    title: str = Field(..., min_length=1, max_length=160)
    content: str = ""
    category: str | None = None
    tags: list[str] | None = None
    pinned: bool | None = None


class CategoryCreateBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)


def _bundle(ctx: Any) -> dict[str, Any]:
    notes = [n.to_dict() for n in ctx.notes.list_notes()]
    return {
        "notes": notes,
        "count": len(notes),
        "categories": ctx.notes.list_categories(),
        "tags": ctx.notes.list_tags(),
        "notes_dir": str(ctx.notes.notes_dir),
    }


@router.get("")
async def list_notes(
    request: Request,
    category: str | None = Query(default=None),
    tag: list[str] | None = Query(default=None),
    q: str | None = Query(default=None),
    pinned_only: bool = Query(default=False),
    sort_by: str = Query(default="updated_at"),
) -> dict[str, Any]:
    ctx = _ctx(request)
    filtered = [
        n.to_dict()
        for n in ctx.notes.list_notes(
            category=category,
            tags=tag,
            query=q,
            pinned_only=pinned_only,
            sort_by=sort_by,
        )
    ]
    return {
        "notes": filtered,
        "count": len(filtered),
        "categories": ctx.notes.list_categories(),
        "tags": ctx.notes.list_tags(),
        "notes_dir": str(ctx.notes.notes_dir),
    }


@router.get("/categories")
async def list_note_categories(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    return {"categories": ctx.notes.list_categories()}


@router.post("/categories")
async def create_note_category(body: CategoryCreateBody, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    try:
        created = ctx.notes.create_category(body.name)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    ctx.autopilot._audit(
        category="NOTES",
        event_type="NOTE_CATEGORY_CREATED",
        summary=f"Not kategorisi oluşturuldu: {created['name']} (notlar/{created['slug']}/)",
    )
    return {
        "category": created,
        "categories": ctx.notes.list_categories(),
    }


@router.delete("/categories/{category_name}")
async def delete_note_category(category_name: str, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    try:
        res = ctx.notes.delete_category(category_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    ctx.autopilot._audit(
        category="NOTES",
        event_type="NOTE_CATEGORY_DELETED",
        summary=f"Not kategorisi silindi: {res['deleted']} ({res['moved_notes']} not Genel'e taşındı)",
    )
    return {
        "ok": True,
        **res,
        **_bundle(ctx),
    }


@router.get("/{note_id}")
async def get_note(note_id: str, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    rec = ctx.notes.get_note(note_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Not bulunamadı.")
    return {"note": rec.to_dict()}


@router.post("")
async def create_note(body: NoteCreateBody, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    try:
        rec = ctx.notes.create_note(
            title=body.title,
            content=body.content,
            category=body.category,
            tags=body.tags,
            pinned=body.pinned,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    ctx.autopilot._audit(
        category="NOTES",
        event_type="NOTE_CREATED",
        summary=f"Not oluşturuldu: {rec.title} ({rec.relative_path})",
    )
    return {
        "note": rec.to_dict(),
        **_bundle(ctx),
    }


@router.put("/{note_id}")
async def update_note(
    note_id: str,
    body: NoteUpdateBody,
    request: Request,
) -> dict[str, Any]:
    ctx = _ctx(request)
    try:
        rec = ctx.notes.update_note(
            note_id=note_id,
            title=body.title,
            content=body.content,
            category=body.category,
            tags=body.tags,
            pinned=body.pinned,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    ctx.autopilot._audit(
        category="NOTES",
        event_type="NOTE_UPDATED",
        summary=f"Not güncellendi: {rec.title} ({rec.relative_path})",
    )
    return {
        "note": rec.to_dict(),
        **_bundle(ctx),
    }


@router.delete("/{note_id}")
async def delete_note(note_id: str, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    try:
        deleted = ctx.notes.delete_note(note_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    ctx.autopilot._audit(
        category="NOTES",
        event_type="NOTE_DELETED",
        summary=f"Not silindi: {deleted.title} ({deleted.relative_path})",
    )
    return {
        "ok": True,
        "deleted": deleted.to_dict(),
        **_bundle(ctx),
    }
