import React, { useState } from 'react';
import { Check, FileText, Loader2, Sparkles } from 'lucide-react';

interface Props {
  loading?: boolean;
  disabled?: boolean;
  variant?: 'buttons' | 'compact';
  size?: 'xs' | 'sm';
  onCopy: () => Promise<boolean | void> | boolean | void;
  onPreview?: () => Promise<boolean | void> | boolean | void;
  copyTitle?: string;
  previewTitle?: string;
}

/**
 * Tek kaynaklı AI Paketi Kopyala + Önizle aksiyon bileşeni.
 * Backtest Stüdyosu (seçili işlem şeridi + işlem tablosu) ve
 * Sinyaller Sayfası (üst bağlam şeridi + sağ liste kartları) aynı bileşeni kullanır.
 */
export const AiDossierActions: React.FC<Props> = ({
  loading = false,
  disabled = false,
  variant = 'buttons',
  size = 'xs',
  onCopy,
  onPreview,
  copyTitle = 'OHLCV + kurulum anatomisi + MFE/MAE içeren hazır AI analiz promptunu panoya kopyala',
  previewTitle = 'AI analiz paketini önizle',
}) => {
  const [copied, setCopied] = useState(false);

  const handleCopyClick = async (e: React.MouseEvent) => {
    e.stopPropagation();
    if (loading || disabled) return;
    const res = await onCopy();
    if (res !== false) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    }
  };

  const handlePreviewClick = async (e: React.MouseEvent) => {
    e.stopPropagation();
    if (loading || disabled || !onPreview) return;
    await onPreview();
  };

  if (variant === 'compact') {
    return (
      <button
        type="button"
        disabled={loading || disabled}
        onClick={handleCopyClick}
        className="rounded border border-purple-500/35 bg-purple-500/10 p-1 text-purple-300 hover:bg-purple-500/25 disabled:opacity-40 transition"
        title={copied ? 'AI paketi kopyalandı' : copyTitle}
      >
        {loading ? (
          <Loader2 className="h-3 w-3 animate-spin" />
        ) : copied ? (
          <Check className="h-3 w-3 text-emerald-400" />
        ) : (
          <Sparkles className="h-3 w-3" />
        )}
      </button>
    );
  }

  const btnPadding =
    size === 'sm' ? 'px-2.5 py-1 text-[11px]' : 'px-2 py-0.5 text-[10px]';
  const iconCls = size === 'sm' ? 'h-3.5 w-3.5' : 'h-3 w-3';

  return (
    <div className="inline-flex items-center gap-1">
      <button
        type="button"
        disabled={loading || disabled}
        onClick={handleCopyClick}
        className={`font-sans inline-flex items-center gap-1 rounded-md border border-purple-500/40 bg-purple-500/15 font-semibold text-purple-200 hover:bg-purple-500/25 disabled:opacity-40 transition ${btnPadding}`}
        title={copyTitle}
      >
        {loading ? (
          <Loader2 className={`${iconCls} animate-spin`} />
        ) : copied ? (
          <Check className={`${iconCls} text-emerald-400`} />
        ) : (
          <Sparkles className={iconCls} />
        )}
        <span>{loading ? '...' : copied ? 'AI Kopyalandı' : 'AI Paketi Kopyala'}</span>
      </button>

      {onPreview && (
        <button
          type="button"
          disabled={loading || disabled}
          onClick={handlePreviewClick}
          className={`font-sans inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 text-slate-300 hover:border-blue-500 hover:text-white disabled:opacity-40 transition ${btnPadding}`}
          title={previewTitle}
        >
          <FileText className={iconCls} />
          <span>Önizle</span>
        </button>
      )}
    </div>
  );
};
