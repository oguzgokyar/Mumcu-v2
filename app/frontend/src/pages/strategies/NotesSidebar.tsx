import React, { useState } from 'react';
import {
  Calendar,
  Clock,
  Folder,
  FolderPlus,
  Pin,
  Plus,
  RefreshCw,
  Search,
  Tag,
  Trash2,
  X,
} from 'lucide-react';
import type { NoteCategoryInfo, NoteTagInfo, StrategyNote } from '../../types';

export type NotesSortBy = 'updated_at' | 'created_at' | 'title';

interface Props {
  notes: StrategyNote[];
  filteredNotes: StrategyNote[];
  categories: NoteCategoryInfo[];
  tags: NoteTagInfo[];
  loading: boolean;
  selectedId: string | null;
  isCreatingNew: boolean;
  draftTitle: string;
  searchQuery: string;
  selectedCategory: string;
  selectedTags: string[];
  pinnedOnly: boolean;
  sortBy: NotesSortBy;
  onChangeSearch: (q: string) => void;
  onSelectCategory: (cat: string) => void;
  onToggleTagFilter: (tag: string) => void;
  onTogglePinnedOnly: () => void;
  onChangeSortBy: (sort: NotesSortBy) => void;
  onClearFilters: () => void;
  onRefresh: () => void;
  onStartNewNote: () => void;
  onSelectNote: (note: StrategyNote) => void;
  onDeleteNote: (note: StrategyNote) => void;
  onCreateCategory: (name: string) => Promise<boolean>;
  onDeleteCategory: (cat: NoteCategoryInfo) => Promise<void>;
  formatDate: (iso?: string | null) => string;
}

export const NotesSidebar: React.FC<Props> = ({
  notes,
  filteredNotes,
  categories,
  tags,
  loading,
  selectedId,
  isCreatingNew,
  draftTitle,
  searchQuery,
  selectedCategory,
  selectedTags,
  pinnedOnly,
  sortBy,
  onChangeSearch,
  onSelectCategory,
  onToggleTagFilter,
  onTogglePinnedOnly,
  onChangeSortBy,
  onClearFilters,
  onRefresh,
  onStartNewNote,
  onSelectNote,
  onDeleteNote,
  onCreateCategory,
  onDeleteCategory,
  formatDate,
}) => {
  const [addingCat, setAddingCat] = useState(false);
  const [newCatName, setNewCatName] = useState('');
  const [catBusy, setCatBusy] = useState(false);

  const hasActiveFilter =
    searchQuery.trim().length > 0 ||
    selectedCategory !== 'ALL' ||
    selectedTags.length > 0 ||
    pinnedOnly;

  const handleSubmitCategory = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = newCatName.trim();
    if (!cleaned || catBusy) return;
    setCatBusy(true);
    try {
      const ok = await onCreateCategory(cleaned);
      if (ok) {
        setNewCatName('');
        setAddingCat(false);
      }
    } finally {
      setCatBusy(false);
    }
  };

  return (
    <div className="lg:col-span-5 xl:col-span-4 flex flex-col gap-3">
      {/* Üst Başlık & Yeni Not */}
      <div className="flex items-center justify-between gap-2 px-1">
        <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">
          Not Başlıkları ({filteredNotes.length}
          {filteredNotes.length !== notes.length ? `/${notes.length}` : ''})
        </span>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={onRefresh}
            disabled={loading}
            className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] text-slate-400 hover:text-white"
            title="notlar/ klasörünü yeniden tara"
          >
            <RefreshCw className={`h-3 w-3 ${loading ? 'animate-spin' : ''}`} />
          </button>
          <button
            type="button"
            onClick={onStartNewNote}
            className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-emerald-500"
          >
            <Plus className="h-3.5 w-3.5" />
            Yeni Not
          </button>
        </div>
      </div>

      {/* Arama, Sıralama, Kategori & Etiket Filtre Paneli */}
      <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-3 space-y-3">
        {/* Metin Arama */}
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-500" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => onChangeSearch(e.target.value)}
            placeholder="Başlık, içerik veya etiket ara..."
            className="w-full rounded-lg border border-slate-800 bg-[#070b12] pl-8 pr-7 py-1.5 text-xs text-slate-100 placeholder:text-slate-500 focus:border-blue-500 focus:outline-none"
          />
          {searchQuery && (
            <button
              type="button"
              onClick={() => onChangeSearch('')}
              className="absolute right-2 top-2 text-slate-500 hover:text-slate-200"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        {/* Sıralama + Sabitlenenler */}
        <div className="flex items-center gap-2">
          <select
            value={sortBy}
            onChange={(e) => onChangeSortBy(e.target.value as NotesSortBy)}
            className="flex-1 rounded-lg border border-slate-800 bg-[#070b12] px-2 py-1.5 text-[11px] text-slate-300 focus:border-blue-500 focus:outline-none"
            title="Sıralama ölçütü"
          >
            <option value="updated_at">Sırala: Son düzenleme</option>
            <option value="created_at">Sırala: Oluşturma tarihi</option>
            <option value="title">Sırala: Başlık (A-Z)</option>
          </select>

          <button
            type="button"
            onClick={onTogglePinnedOnly}
            className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-[11px] transition ${
              pinnedOnly
                ? 'border-amber-500/50 bg-amber-500/15 text-amber-300'
                : 'border-slate-800 bg-[#070b12] text-slate-400 hover:text-white'
            }`}
            title="Yalnızca sabitlenmiş notları göster"
          >
            <Pin className="h-3 w-3" />
            Sabitli
          </button>
        </div>

        {/* Özel Kategoriler / Klasörler */}
        <div className="space-y-1.5 border-t border-slate-800/70 pt-2.5">
          <div className="flex items-center justify-between">
            <span className="inline-flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
              <Folder className="h-3 w-3 text-blue-400" />
              Kategoriler (notlar/)
            </span>
            <button
              type="button"
              onClick={() => setAddingCat((v) => !v)}
              className="inline-flex items-center gap-1 text-[10px] font-medium text-blue-400 hover:text-blue-300"
            >
              <FolderPlus className="h-3 w-3" />
              {addingCat ? 'İptal' : 'Yeni Kategori'}
            </button>
          </div>

          {addingCat && (
            <form onSubmit={handleSubmitCategory} className="flex items-center gap-1.5 pt-0.5">
              <input
                type="text"
                value={newCatName}
                onChange={(e) => setNewCatName(e.target.value)}
                placeholder="Örn: Piyasa Analizi, Psikoloji..."
                autoFocus
                className="flex-1 rounded-md border border-slate-700 bg-[#070b12] px-2 py-1 text-[11px] text-white placeholder:text-slate-500 focus:border-blue-500 focus:outline-none"
              />
              <button
                type="submit"
                disabled={catBusy || !newCatName.trim()}
                className="rounded-md bg-blue-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-blue-500 disabled:opacity-40"
              >
                Ekle
              </button>
            </form>
          )}

          <div className="flex flex-wrap gap-1.5">
            <button
              type="button"
              onClick={() => onSelectCategory('ALL')}
              className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] transition ${
                selectedCategory === 'ALL'
                  ? 'border-blue-500/60 bg-blue-600/20 text-blue-200 font-medium'
                  : 'border-slate-800 bg-[#070b12] text-slate-400 hover:text-white'
              }`}
            >
              <span>Tümü</span>
              <span className="font-num text-[10px] opacity-75">({notes.length})</span>
            </button>

            {categories.map((cat) => {
              const active = selectedCategory.toLowerCase() === cat.name.toLowerCase();
              return (
                <div
                  key={cat.name}
                  className={`inline-flex items-center rounded-md border text-[11px] transition ${
                    active
                      ? 'border-blue-500/60 bg-blue-600/20 text-blue-200 font-medium'
                      : 'border-slate-800 bg-[#070b12] text-slate-300 hover:border-slate-700'
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => onSelectCategory(cat.name)}
                    className="inline-flex items-center gap-1 px-2 py-1"
                    title={cat.slug ? `notlar/${cat.slug}/` : 'notlar/'}
                  >
                    <span>{cat.name}</span>
                    <span className="font-num text-[10px] opacity-70">({cat.count})</span>
                  </button>
                  {!cat.is_default && (
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        onDeleteCategory(cat);
                      }}
                      className="pr-1.5 pl-0.5 text-slate-500 hover:text-rose-400"
                      title={`"${cat.name}" kategorisini sil (notlar Genel'e taşınır)`}
                    >
                      <X className="h-3 w-3" />
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        </div>

        {/* Etiket Filtresi */}
        {tags.length > 0 && (
          <div className="space-y-1.5 border-t border-slate-800/70 pt-2.5">
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                <Tag className="h-3 w-3 text-cyan-400" />
                Etiketler
              </span>
              {selectedTags.length > 0 && (
                <span className="text-[10px] text-cyan-300">{selectedTags.length} seçili</span>
              )}
            </div>
            <div className="flex flex-wrap gap-1.5 max-h-24 overflow-y-auto">
              {tags.map((t) => {
                const active = selectedTags.some((st) => st.toLowerCase() === t.name.toLowerCase());
                return (
                  <button
                    key={t.name}
                    type="button"
                    onClick={() => onToggleTagFilter(t.name)}
                    className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] transition ${
                      active
                        ? 'border-cyan-500/60 bg-cyan-500/20 text-cyan-200 font-medium'
                        : 'border-slate-800 bg-[#070b12] text-slate-400 hover:border-slate-700 hover:text-slate-200'
                    }`}
                  >
                    <span>#{t.name}</span>
                    <span className="font-num opacity-70">{t.count}</span>
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {hasActiveFilter && (
          <div className="flex justify-end border-t border-slate-800/70 pt-2">
            <button
              type="button"
              onClick={onClearFilters}
              className="inline-flex items-center gap-1 text-[11px] text-amber-300 hover:text-amber-200"
            >
              <X className="h-3 w-3" />
              Filtreleri Temizle
            </button>
          </div>
        )}
      </div>

      {/* Yeni Taslak Kartı */}
      {isCreatingNew && (
        <div className="rounded-xl border border-emerald-500/60 bg-emerald-500/10 p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-semibold text-emerald-300 truncate">
              {draftTitle.trim() || 'Yeni Not (Taslak)'}
            </span>
            <span className="rounded bg-emerald-500/20 px-1.5 py-0.5 text-[9px] font-semibold uppercase text-emerald-200">
              Taslak
            </span>
          </div>
          <div className="text-[10px] text-emerald-200/70 mt-1">
            Kaydedildiğinde notlar/ altında .md dosyası oluşturulur.
          </div>
        </div>
      )}

      {/* Not Başlık Listesi */}
      <div className="flex flex-col gap-2 max-h-[600px] overflow-y-auto pr-0.5">
        {loading && notes.length === 0 ? (
          <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-6 text-center text-xs text-slate-500">
            Notlar yükleniyor...
          </div>
        ) : filteredNotes.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-800 p-6 text-center text-xs text-slate-500">
            {notes.length === 0
              ? 'Henüz not eklenmedi. "Yeni Not" düğmesiyle başlayabilirsiniz.'
              : 'Seçili filtrelere uyan not bulunamadı.'}
          </div>
        ) : (
          filteredNotes.map((note) => {
            const isSel = !isCreatingNew && selectedId === note.id;
            return (
              <div
                key={note.id}
                onClick={() => onSelectNote(note)}
                className={`group cursor-pointer rounded-xl border p-3 transition ${
                  isSel
                    ? 'border-blue-500/60 bg-blue-500/10'
                    : 'border-slate-800/80 bg-[#0d1320] hover:border-slate-700'
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      {note.pinned && <Pin className="h-3 w-3 shrink-0 text-amber-400" />}
                      <span className="text-xs font-semibold text-white truncate">{note.title}</span>
                    </div>

                    {note.preview && (
                      <p className="text-[11px] text-slate-400 mt-1 line-clamp-2 leading-snug">
                        {note.preview}
                      </p>
                    )}

                    {/* Kategori & Etiketler */}
                    <div className="flex flex-wrap items-center gap-1 mt-2">
                      <span className="inline-flex items-center gap-1 rounded bg-blue-500/15 border border-blue-500/25 px-1.5 py-0.5 text-[9px] font-medium text-blue-200">
                        <Folder className="h-2.5 w-2.5" />
                        {note.category}
                      </span>
                      {note.tags.slice(0, 4).map((tag) => (
                        <span
                          key={tag}
                          className="rounded-full bg-slate-800/90 px-1.5 py-0.5 text-[9px] text-cyan-300"
                        >
                          #{tag}
                        </span>
                      ))}
                      {note.tags.length > 4 && (
                        <span className="text-[9px] text-slate-500">+{note.tags.length - 4}</span>
                      )}
                    </div>

                    {/* Oluşturma & Düzenleme Zamanları */}
                    <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[10px] text-slate-500">
                      <span className="inline-flex items-center gap-1" title="Oluşturma zamanı">
                        <Calendar className="h-2.5 w-2.5" />
                        Oluş: {formatDate(note.created_at)}
                      </span>
                      <span className="inline-flex items-center gap-1" title="Son düzenleme zamanı">
                        <Clock className="h-2.5 w-2.5" />
                        Düz: {formatDate(note.updated_at)}
                      </span>
                    </div>
                  </div>

                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onDeleteNote(note);
                    }}
                    className="rounded p-1 text-slate-500 opacity-60 group-hover:opacity-100 hover:bg-rose-500/15 hover:text-rose-400"
                    title="Notu sil"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};
