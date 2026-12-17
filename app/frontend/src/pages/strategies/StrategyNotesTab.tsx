import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Calendar,
  Clock,
  Columns2,
  Edit3,
  Eye,
  FileText,
  Folder,
  FolderPlus,
  Pin,
  Plus,
  RotateCcw,
  Save,
  Tag,
  Trash2,
  X,
} from 'lucide-react';
import { api } from '../../services/api';
import type { NoteCategoryInfo, NoteTagInfo, StrategyNote } from '../../types';
import { MarkdownPreview } from './MarkdownPreview';
import { NotesSidebar, type NotesSortBy } from './NotesSidebar';

type ViewMode = 'edit' | 'split' | 'preview';

interface Props {
  initialNoteId?: string;
  onNoteSelect?: (noteId?: string) => void;
  onCountChange?: (count: number) => void;
  onFlash: (kind: 'ok' | 'err', text: string) => void;
}

function formatDateTr(iso?: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString('tr-TR', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function arraysEqualCaseInsensitive(a: string[], b: string[]): boolean {
  if (a.length !== b.length) return false;
  return a.every((v, idx) => v.toLowerCase() === b[idx].toLowerCase());
}

export const StrategyNotesTab: React.FC<Props> = ({
  initialNoteId,
  onNoteSelect,
  onCountChange,
  onFlash,
}) => {
  const [notes, setNotes] = useState<StrategyNote[]>([]);
  const [categories, setCategories] = useState<NoteCategoryInfo[]>([]);
  const [allTags, setAllTags] = useState<NoteTagInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  const [selectedId, setSelectedId] = useState<string | null>(initialNoteId || null);
  const [isCreatingNew, setIsCreatingNew] = useState(false);

  const [draftTitle, setDraftTitle] = useState('');
  const [draftContent, setDraftContent] = useState('');
  const [draftCategory, setDraftCategory] = useState<string>('Genel');
  const [draftTags, setDraftTags] = useState<string[]>([]);
  const [draftPinned, setDraftPinned] = useState(false);

  const [tagInput, setTagInput] = useState('');
  const [inlineNewCatOpen, setInlineNewCatOpen] = useState(false);
  const [inlineNewCatName, setInlineNewCatName] = useState('');

  // Filtreler
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedCategory, setSelectedCategory] = useState<string>('ALL');
  const [selectedTags, setSelectedTags] = useState<string[]>([]);
  const [pinnedOnly, setPinnedOnly] = useState(false);
  const [sortBy, setSortBy] = useState<NotesSortBy>('updated_at');
  const [viewMode, setViewMode] = useState<ViewMode>('edit');

  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const titleInputRef = useRef<HTMLInputElement | null>(null);

  const selectedNote = useMemo(
    () => (isCreatingNew ? null : notes.find((n) => n.id === selectedId) || null),
    [isCreatingNew, notes, selectedId]
  );

  const isDirty = useMemo(() => {
    if (isCreatingNew) {
      return (
        draftTitle.trim().length > 0 ||
        draftContent.trim().length > 0 ||
        draftTags.length > 0
      );
    }
    if (!selectedNote) return false;
    return (
      draftTitle !== selectedNote.title ||
      draftContent !== selectedNote.content ||
      draftCategory !== selectedNote.category ||
      !arraysEqualCaseInsensitive(draftTags, selectedNote.tags) ||
      draftPinned !== Boolean(selectedNote.pinned)
    );
  }, [isCreatingNew, selectedNote, draftTitle, draftContent, draftCategory, draftTags, draftPinned]);

  const syncDraftFromNote = useCallback((note: StrategyNote | null) => {
    if (!note) {
      setDraftTitle('');
      setDraftContent('');
      setDraftCategory('Genel');
      setDraftTags([]);
      setDraftPinned(false);
      setTagInput('');
      return;
    }
    setDraftTitle(note.title);
    setDraftContent(note.content);
    setDraftCategory(note.category || 'Genel');
    setDraftTags(note.tags || []);
    setDraftPinned(Boolean(note.pinned));
    setTagInput('');
  }, []);

  const loadNotes = useCallback(
    async (preferId?: string | null) => {
      setLoading(true);
      try {
        const res = await api.getNotes();
        setNotes(res.notes);
        setCategories(res.categories);
        setAllTags(res.tags);
        onCountChange?.(res.count);

        const targetId = preferId ?? initialNoteId ?? selectedId;
        const found = targetId ? res.notes.find((n) => n.id === targetId) : null;
        if (found) {
          setIsCreatingNew(false);
          setSelectedId(found.id);
          syncDraftFromNote(found);
        } else if (res.notes.length > 0) {
          setIsCreatingNew(false);
          setSelectedId(res.notes[0].id);
          syncDraftFromNote(res.notes[0]);
        } else {
          setSelectedId(null);
          syncDraftFromNote(null);
        }
      } catch (e) {
        onFlash('err', `Notlar yüklenemedi: ${(e as Error).message}`);
      } finally {
        setLoading(false);
      }
    },
    [initialNoteId, onCountChange, onFlash, selectedId, syncDraftFromNote]
  );

  useEffect(() => {
    loadNotes(initialNoteId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const confirmDiscardIfDirty = useCallback(() => {
    if (!isDirty) return true;
    return window.confirm(
      'Kaydedilmemiş değişiklikler var. Devam ederseniz değişiklikler kaybolacak. Devam edilsin mi?'
    );
  }, [isDirty]);

  const handleSelectNote = (note: StrategyNote) => {
    if (!isCreatingNew && note.id === selectedId) return;
    if (!confirmDiscardIfDirty()) return;
    setIsCreatingNew(false);
    setSelectedId(note.id);
    syncDraftFromNote(note);
    onNoteSelect?.(note.id);
  };

  const handleStartNewNote = () => {
    if (!confirmDiscardIfDirty()) return;
    setIsCreatingNew(true);
    setSelectedId(null);
    setDraftTitle('');
    setDraftContent('');
    setDraftCategory(selectedCategory !== 'ALL' ? selectedCategory : 'Genel');
    setDraftTags([...selectedTags]);
    setDraftPinned(false);
    setTagInput('');
    setViewMode('edit');
    onNoteSelect?.(undefined);
    window.setTimeout(() => titleInputRef.current?.focus(), 30);
  };

  const handleCreateCategory = async (name: string): Promise<boolean> => {
    try {
      const res = await api.createNoteCategory(name);
      setCategories(res.categories);
      onFlash('ok', `Kategori oluşturuldu: ${res.category.name} (notlar/${res.category.slug}/)`);
      return true;
    } catch (e) {
      onFlash('err', (e as Error).message);
      return false;
    }
  };

  const handleDeleteCategory = async (cat: NoteCategoryInfo): Promise<void> => {
    const msg =
      cat.count > 0
        ? `"${cat.name}" kategorisi silinsin mi? İçindeki ${cat.count} not "Genel" kategorisine taşınacaktır.`
        : `"${cat.name}" boş kategorisi silinsin mi?`;
    if (!window.confirm(msg)) return;
    try {
      const res = await api.deleteNoteCategory(cat.name);
      setNotes(res.notes);
      setCategories(res.categories);
      setAllTags(res.tags);
      onCountChange?.(res.count);
      if (selectedCategory.toLowerCase() === cat.name.toLowerCase()) {
        setSelectedCategory('ALL');
      }
      if (draftCategory.toLowerCase() === cat.name.toLowerCase()) {
        setDraftCategory('Genel');
      }
      if (selectedId) {
        const refreshed = res.notes.find((n) => n.id === selectedId);
        if (refreshed && !isDirty) syncDraftFromNote(refreshed);
      }
      onFlash(
        'ok',
        res.moved_notes > 0
          ? `"${cat.name}" kategorisi silindi, ${res.moved_notes} not Genel kategorisine taşındı.`
          : `"${cat.name}" kategorisi silindi.`
      );
    } catch (e) {
      onFlash('err', (e as Error).message);
    }
  };

  const addDraftTags = (raw: string) => {
    const parts = raw
      .split(',')
      .map((s) => s.trim().replace(/^#+/, '').trim())
      .filter(Boolean);
    if (parts.length === 0) return;
    setDraftTags((prev) => {
      const next = [...prev];
      for (const p of parts) {
        if (p.length <= 40 && !next.some((x) => x.toLowerCase() === p.toLowerCase())) {
          next.push(p);
        }
      }
      return next.slice(0, 20);
    });
    setTagInput('');
  };

  const removeDraftTag = (tagToRemove: string) => {
    setDraftTags((prev) => prev.filter((t) => t.toLowerCase() !== tagToRemove.toLowerCase()));
  };

  const handleSave = useCallback(async () => {
    const cleanTitle = draftTitle.trim();
    if (!cleanTitle) {
      onFlash('err', 'Lütfen not için bir başlık girin.');
      titleInputRef.current?.focus();
      return;
    }

    // Inputta bekleyen etiket varsa kaydetmeden önce dahil et
    let finalTags = [...draftTags];
    if (tagInput.trim()) {
      for (const part of tagInput.split(',')) {
        const cleaned = part.trim().replace(/^#+/, '').trim();
        if (cleaned && !finalTags.some((t) => t.toLowerCase() === cleaned.toLowerCase())) {
          finalTags.push(cleaned);
        }
      }
    }

    setSaving(true);
    try {
      const payload = {
        title: cleanTitle,
        content: draftContent,
        category: draftCategory || 'Genel',
        tags: finalTags,
        pinned: draftPinned,
      };
      const res =
        isCreatingNew || !selectedNote
          ? await api.createNote(payload)
          : await api.updateNote(selectedNote.id, payload);

      setNotes(res.notes);
      setCategories(res.categories);
      setAllTags(res.tags);
      onCountChange?.(res.count);
      setIsCreatingNew(false);
      setSelectedId(res.note.id);
      syncDraftFromNote(res.note);
      onNoteSelect?.(res.note.id);
      onFlash('ok', `Not kaydedildi: ${res.note.relative_path}`);
    } catch (e) {
      onFlash('err', (e as Error).message);
    } finally {
      setSaving(false);
    }
  }, [
    draftCategory,
    draftContent,
    draftPinned,
    draftTags,
    draftTitle,
    isCreatingNew,
    onCountChange,
    onFlash,
    onNoteSelect,
    selectedNote,
    syncDraftFromNote,
    tagInput,
  ]);

  // Ctrl+S / Cmd+S ile hızlı kaydetme
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
        if (isCreatingNew || selectedNote) {
          e.preventDefault();
          if (!saving) handleSave();
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [handleSave, isCreatingNew, saving, selectedNote]);

  const handleDelete = async (note: StrategyNote) => {
    if (!window.confirm(`"${note.title}" (${note.relative_path}) kalıcı olarak silinsin mi?`)) {
      return;
    }
    setSaving(true);
    try {
      const res = await api.deleteNote(note.id);
      setNotes(res.notes);
      setCategories(res.categories);
      setAllTags(res.tags);
      onCountChange?.(res.count);

      if (selectedId === note.id) {
        const next = res.notes[0] || null;
        setIsCreatingNew(false);
        setSelectedId(next?.id || null);
        syncDraftFromNote(next);
        onNoteSelect?.(next?.id);
      }
      onFlash('ok', `"${note.title}" silindi (${note.relative_path}).`);
    } catch (e) {
      onFlash('err', (e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const insertSnippet = (before: string, after = '', fallbackText = '') => {
    const el = textareaRef.current;
    if (!el) {
      setDraftContent(
        (prev) => `${prev}${prev.endsWith('\n') || !prev ? '' : '\n'}${before}${fallbackText}${after}`
      );
      return;
    }
    const start = el.selectionStart;
    const end = el.selectionEnd;
    const selected = draftContent.slice(start, end) || fallbackText;
    const next = `${draftContent.slice(0, start)}${before}${selected}${after}${draftContent.slice(end)}`;
    setDraftContent(next);
    window.setTimeout(() => {
      el.focus();
      const cursorPos = start + before.length + selected.length + after.length;
      el.setSelectionRange(cursorPos, cursorPos);
    }, 10);
  };

  const filteredNotes = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const list = notes.filter((n) => {
      if (selectedCategory !== 'ALL' && n.category.toLowerCase() !== selectedCategory.toLowerCase()) {
        return false;
      }
      if (pinnedOnly && !n.pinned) return false;
      if (selectedTags.length > 0) {
        const noteTagsLower = new Set(n.tags.map((t) => t.toLowerCase()));
        if (!selectedTags.every((st) => noteTagsLower.has(st.toLowerCase()))) {
          return false;
        }
      }
      if (!q) return true;
      return (
        n.title.toLowerCase().includes(q) ||
        n.content.toLowerCase().includes(q) ||
        n.category.toLowerCase().includes(q) ||
        n.file_name.toLowerCase().includes(q) ||
        n.tags.some((t) => t.toLowerCase().includes(q))
      );
    });

    const sortGroup = (arr: StrategyNote[]) => {
      if (sortBy === 'created_at') {
        return [...arr].sort((a, b) => (b.created_at || '').localeCompare(a.created_at || ''));
      }
      if (sortBy === 'title') {
        return [...arr].sort((a, b) => a.title.localeCompare(b.title, 'tr'));
      }
      return [...arr].sort((a, b) => (b.updated_at || '').localeCompare(a.updated_at || ''));
    };

    const pinned = sortGroup(list.filter((n) => n.pinned));
    const regular = sortGroup(list.filter((n) => !n.pinned));
    return [...pinned, ...regular];
  }, [notes, searchQuery, selectedCategory, selectedTags, pinnedOnly, sortBy]);

  const suggestedTags = useMemo(
    () =>
      allTags
        .filter((t) => !draftTags.some((d) => d.toLowerCase() === t.name.toLowerCase()))
        .slice(0, 8),
    [allTags, draftTags]
  );

  const wordCount = useMemo(() => {
    const trimmed = draftContent.trim();
    return trimmed ? trimmed.split(/\s+/).length : 0;
  }, [draftContent]);

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      {/* SOL PANEL: Arama, Özel Kategoriler, Etiket Filtresi ve Başlık Listesi */}
      <NotesSidebar
        notes={notes}
        filteredNotes={filteredNotes}
        categories={categories}
        tags={allTags}
        loading={loading}
        selectedId={selectedId}
        isCreatingNew={isCreatingNew}
        draftTitle={draftTitle}
        searchQuery={searchQuery}
        selectedCategory={selectedCategory}
        selectedTags={selectedTags}
        pinnedOnly={pinnedOnly}
        sortBy={sortBy}
        onChangeSearch={setSearchQuery}
        onSelectCategory={setSelectedCategory}
        onToggleTagFilter={(tag) =>
          setSelectedTags((prev) =>
            prev.some((t) => t.toLowerCase() === tag.toLowerCase())
              ? prev.filter((t) => t.toLowerCase() !== tag.toLowerCase())
              : [...prev, tag]
          )
        }
        onTogglePinnedOnly={() => setPinnedOnly((v) => !v)}
        onChangeSortBy={setSortBy}
        onClearFilters={() => {
          setSearchQuery('');
          setSelectedCategory('ALL');
          setSelectedTags([]);
          setPinnedOnly(false);
        }}
        onRefresh={() => loadNotes(selectedId)}
        onStartNewNote={handleStartNewNote}
        onSelectNote={handleSelectNote}
        onDeleteNote={handleDelete}
        onCreateCategory={handleCreateCategory}
        onDeleteCategory={handleDeleteCategory}
        formatDate={formatDateTr}
      />

      {/* SAĞ PANEL: Not İçeriği, Özel Kategori, Etiketleme & Zaman Bilgisi */}
      <div className="lg:col-span-7 xl:col-span-8">
        {isCreatingNew || selectedNote ? (
          <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4 sm:p-5 flex flex-col gap-3.5">
            {/* Başlık + Özel Kategori Seçici + Pin */}
            <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2.5">
              <input
                ref={titleInputRef}
                type="text"
                value={draftTitle}
                onChange={(e) => setDraftTitle(e.target.value)}
                placeholder="Not başlığını yazın..."
                className="flex-1 rounded-lg border border-slate-800 bg-[#070b12] px-3 py-2 text-sm font-semibold text-white placeholder:text-slate-500 focus:border-blue-500 focus:outline-none"
              />

              <div className="flex items-center gap-1.5">
                <div className="inline-flex items-center rounded-lg border border-slate-800 bg-[#070b12] px-2">
                  <Folder className="h-3.5 w-3.5 text-blue-400 shrink-0" />
                  <select
                    value={draftCategory}
                    onChange={(e) => setDraftCategory(e.target.value)}
                    className="bg-transparent px-1.5 py-2 text-xs text-slate-200 focus:outline-none"
                    title="Not kategorisi (alt klasör)"
                  >
                    {categories.length === 0 && <option value="Genel">Genel</option>}
                    {categories.map((c) => (
                      <option key={c.name} value={c.name} className="bg-[#0d1320] text-slate-100">
                        {c.name}
                      </option>
                    ))}
                  </select>
                </div>

                <button
                  type="button"
                  onClick={() => setInlineNewCatOpen((v) => !v)}
                  className="inline-flex items-center justify-center rounded-lg border border-slate-800 bg-[#070b12] p-2 text-slate-400 hover:border-blue-500 hover:text-blue-300"
                  title="Yeni özel kategori oluştur"
                >
                  <FolderPlus className="h-3.5 w-3.5" />
                </button>

                <button
                  type="button"
                  onClick={() => setDraftPinned((p) => !p)}
                  className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-2 text-xs transition ${
                    draftPinned
                      ? 'border-amber-500/50 bg-amber-500/15 text-amber-300'
                      : 'border-slate-800 bg-[#070b12] text-slate-400 hover:text-white'
                  }`}
                  title={draftPinned ? 'Sabitlemeyi kaldır' : 'Notu üste sabitle'}
                >
                  <Pin className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>

            {/* Editör İçi Hızlı Yeni Kategori Satırı */}
            {inlineNewCatOpen && (
              <div className="flex items-center gap-2 rounded-lg border border-blue-500/30 bg-blue-500/5 px-3 py-2">
                <FolderPlus className="h-3.5 w-3.5 text-blue-400 shrink-0" />
                <input
                  type="text"
                  value={inlineNewCatName}
                  onChange={(e) => setInlineNewCatName(e.target.value)}
                  onKeyDown={async (e) => {
                    if (e.key === 'Enter' && inlineNewCatName.trim()) {
                      e.preventDefault();
                      const name = inlineNewCatName.trim();
                      const ok = await handleCreateCategory(name);
                      if (ok) {
                        setDraftCategory(name);
                        setInlineNewCatName('');
                        setInlineNewCatOpen(false);
                      }
                    }
                  }}
                  placeholder="Yeni kategori adı yazın (örn: Haftalık Değerlendirme)..."
                  className="flex-1 bg-transparent text-xs text-white placeholder:text-slate-500 focus:outline-none"
                  autoFocus
                />
                <button
                  type="button"
                  disabled={!inlineNewCatName.trim()}
                  onClick={async () => {
                    const name = inlineNewCatName.trim();
                    if (!name) return;
                    const ok = await handleCreateCategory(name);
                    if (ok) {
                      setDraftCategory(name);
                      setInlineNewCatName('');
                      setInlineNewCatOpen(false);
                    }
                  }}
                  className="rounded-md bg-blue-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-blue-500 disabled:opacity-40"
                >
                  Oluştur & Seç
                </button>
                <button
                  type="button"
                  onClick={() => setInlineNewCatOpen(false)}
                  className="text-slate-500 hover:text-slate-200"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            )}

            {/* Etiketleme (Tags) Alanı */}
            <div className="rounded-lg border border-slate-800/80 bg-[#090e18] px-3 py-2 space-y-2">
              <div className="flex flex-wrap items-center gap-1.5">
                <Tag className="h-3.5 w-3.5 text-cyan-400 shrink-0" />
                {draftTags.map((tag) => (
                  <span
                    key={tag}
                    className="inline-flex items-center gap-1 rounded-full border border-cyan-500/40 bg-cyan-500/15 px-2 py-0.5 text-[11px] text-cyan-200"
                  >
                    <span>#{tag}</span>
                    <button
                      type="button"
                      onClick={() => removeDraftTag(tag)}
                      className="text-cyan-300/70 hover:text-white"
                      title="Etiketi kaldır"
                    >
                      <X className="h-2.5 w-2.5" />
                    </button>
                  </span>
                ))}
                <input
                  type="text"
                  value={tagInput}
                  onChange={(e) => setTagInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ',') {
                      e.preventDefault();
                      addDraftTags(tagInput);
                    } else if (e.key === 'Backspace' && !tagInput && draftTags.length > 0) {
                      removeDraftTag(draftTags[draftTags.length - 1]);
                    }
                  }}
                  onBlur={() => {
                    if (tagInput.trim()) addDraftTags(tagInput);
                  }}
                  placeholder="Etiket ekle (Enter veya virgül)..."
                  className="min-w-[160px] flex-1 bg-transparent text-xs text-slate-200 placeholder:text-slate-500 focus:outline-none"
                />
              </div>

              {suggestedTags.length > 0 && (
                <div className="flex flex-wrap items-center gap-1 pt-1 border-t border-slate-800/60">
                  <span className="text-[10px] text-slate-500 mr-1">Hızlı ekle:</span>
                  {suggestedTags.map((t) => (
                    <button
                      key={t.name}
                      type="button"
                      onClick={() => addDraftTags(t.name)}
                      className="rounded-full border border-slate-800 bg-[#070b12] px-2 py-0.5 text-[10px] text-slate-400 hover:border-cyan-500/40 hover:text-cyan-200"
                    >
                      + #{t.name}
                    </button>
                  ))}
                </div>
              )}
            </div>

            {/* Oluşturma & Son Düzenleme Zamanları + Dosya Yolu */}
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 pb-3 text-[11px] text-slate-400">
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                <span className="inline-flex items-center gap-1.5">
                  <Calendar className="h-3.5 w-3.5 text-slate-500" />
                  <span className="text-slate-500">Oluşturma:</span>
                  <span className="font-num text-slate-200">
                    {selectedNote ? formatDateTr(selectedNote.created_at) : 'Kaydedilince atanır'}
                  </span>
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <Clock className="h-3.5 w-3.5 text-slate-500" />
                  <span className="text-slate-500">Son Düzenleme:</span>
                  <span className="font-num text-slate-200">
                    {selectedNote ? formatDateTr(selectedNote.updated_at) : '—'}
                  </span>
                </span>
              </div>

              <span className="inline-flex items-center gap-1 font-mono text-[10px] text-slate-500">
                <FileText className="h-3 w-3" />
                {selectedNote ? selectedNote.relative_path : `notlar/${draftCategory === 'Genel' ? '' : '<kategori>/'}<yeni>.md`}
              </span>
            </div>

            {/* Görünüm Modu + Markdown Araç Çubuğu */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1">
                {viewMode !== 'preview' && (
                  <>
                    <button
                      type="button"
                      onClick={() => insertSnippet('## ', '', 'Alt Başlık')}
                      className="rounded border border-slate-800 bg-[#070b12] px-2 py-1 text-[11px] text-slate-300 hover:border-slate-600 hover:text-white"
                    >
                      H2
                    </button>
                    <button
                      type="button"
                      onClick={() => insertSnippet('**', '**', 'kalın')}
                      className="rounded border border-slate-800 bg-[#070b12] px-2 py-1 text-[11px] font-bold text-slate-300 hover:border-slate-600 hover:text-white"
                    >
                      B
                    </button>
                    <button
                      type="button"
                      onClick={() => insertSnippet('*', '*', 'italik')}
                      className="rounded border border-slate-800 bg-[#070b12] px-2 py-1 text-[11px] italic text-slate-300 hover:border-slate-600 hover:text-white"
                    >
                      I
                    </button>
                    <button
                      type="button"
                      onClick={() => insertSnippet('- ', '', 'Madde')}
                      className="rounded border border-slate-800 bg-[#070b12] px-2 py-1 text-[11px] text-slate-300 hover:border-slate-600 hover:text-white"
                    >
                      Liste
                    </button>
                    <button
                      type="button"
                      onClick={() => insertSnippet('- [ ] ', '', 'Görev')}
                      className="rounded border border-slate-800 bg-[#070b12] px-2 py-1 text-[11px] text-slate-300 hover:border-slate-600 hover:text-white"
                    >
                      Görev
                    </button>
                    <button
                      type="button"
                      onClick={() => insertSnippet('```\n', '\n```', 'kod veya kural')}
                      className="rounded border border-slate-800 bg-[#070b12] px-2 py-1 font-mono text-[11px] text-slate-300 hover:border-slate-600 hover:text-white"
                    >
                      {'</>'}
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        insertSnippet(`> ${new Date().toLocaleString('tr-TR')} — `, '', 'Gözlem')
                      }
                      className="rounded border border-slate-800 bg-[#070b12] px-2 py-1 text-[11px] text-slate-300 hover:border-slate-600 hover:text-white"
                    >
                      Tarih
                    </button>
                  </>
                )}
              </div>

              <div className="inline-flex rounded-lg border border-slate-800 bg-[#070b12] p-0.5">
                <button
                  type="button"
                  onClick={() => setViewMode('edit')}
                  className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] transition ${
                    viewMode === 'edit' ? 'bg-slate-800 text-white' : 'text-slate-400 hover:text-white'
                  }`}
                >
                  <Edit3 className="h-3 w-3" />
                  Düzenle
                </button>
                <button
                  type="button"
                  onClick={() => setViewMode('split')}
                  className={`hidden md:inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] transition ${
                    viewMode === 'split' ? 'bg-slate-800 text-white' : 'text-slate-400 hover:text-white'
                  }`}
                >
                  <Columns2 className="h-3 w-3" />
                  Bölünmüş
                </button>
                <button
                  type="button"
                  onClick={() => setViewMode('preview')}
                  className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] transition ${
                    viewMode === 'preview' ? 'bg-slate-800 text-white' : 'text-slate-400 hover:text-white'
                  }`}
                >
                  <Eye className="h-3 w-3" />
                  Önizleme
                </button>
              </div>
            </div>

            {/* İçerik Alanı */}
            <div className={viewMode === 'split' ? 'grid grid-cols-1 md:grid-cols-2 gap-3' : 'block'}>
              {viewMode !== 'preview' && (
                <textarea
                  ref={textareaRef}
                  value={draftContent}
                  onChange={(e) => setDraftContent(e.target.value)}
                  placeholder="Notlarınızı Markdown formatında yazın... (Kaydetmek için Ctrl+S)"
                  rows={16}
                  className="w-full min-h-[380px] resize-y rounded-lg border border-slate-800 bg-[#070b12] p-3.5 font-mono text-xs leading-relaxed text-slate-100 placeholder:text-slate-600 focus:border-blue-500 focus:outline-none"
                />
              )}
              {viewMode !== 'edit' && (
                <div className="min-h-[380px] max-h-[540px] overflow-y-auto rounded-lg border border-slate-800 bg-[#090e18] p-4">
                  <MarkdownPreview content={draftContent} />
                </div>
              )}
            </div>

            {/* Alt Aksiyon Çubuğu */}
            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-800/80 pt-3">
              <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
                <span>{wordCount} kelime</span>
                <span>· Proje güncellendiğinde notlar/ klasörü otomatik GitHub&apos;a dahil edilir</span>
                {isDirty && (
                  <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
                    Kaydedilmedi
                  </span>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {isDirty && (
                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => {
                      if (isCreatingNew) {
                        const first = notes[0] || null;
                        setIsCreatingNew(false);
                        setSelectedId(first?.id || null);
                        syncDraftFromNote(first);
                      } else if (selectedNote) {
                        syncDraftFromNote(selectedNote);
                      }
                    }}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-800 px-3 py-1.5 text-xs text-slate-400 hover:text-white"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    Geri Al
                  </button>
                )}

                {selectedNote && !isCreatingNew && (
                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => handleDelete(selectedNote)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs text-rose-300 hover:bg-rose-500/20 disabled:opacity-50"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    Sil
                  </button>
                )}

                <button
                  type="button"
                  disabled={saving || (!isDirty && !isCreatingNew)}
                  onClick={handleSave}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-blue-500 disabled:opacity-40"
                >
                  <Save className="h-3.5 w-3.5" />
                  {saving ? 'Kaydediliyor...' : isCreatingNew ? 'Oluştur & Kaydet' : 'Kaydet'}
                </button>
              </div>
            </div>
          </div>
        ) : (
          <div className="rounded-xl border border-dashed border-slate-800 bg-[#0d1320]/60 p-12 text-center flex flex-col items-center justify-center gap-3">
            <div className="rounded-xl bg-blue-500/10 p-3 text-blue-400">
              <FileText className="h-6 w-6" />
            </div>
            <div>
              <h3 className="text-sm font-semibold text-white">Not Defteri</h3>
              <p className="text-xs text-slate-400 mt-1 max-w-md">
                Özel kategoriler oluşturun, etiketler ekleyin ve tüm notlarınızı proje ana dizinindeki{' '}
                <code className="text-cyan-300">notlar/</code> klasöründe Markdown olarak saklayın.
              </p>
            </div>
            <button
              type="button"
              onClick={handleStartNewNote}
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-500"
            >
              <Plus className="h-3.5 w-3.5" />
              İlk Notu Oluştur
            </button>
          </div>
        )}
      </div>
    </div>
  );
};
