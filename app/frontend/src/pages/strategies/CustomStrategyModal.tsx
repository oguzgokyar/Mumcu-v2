import React from 'react';
import { CheckCircle2, FlaskConical, Save, Upload, X } from 'lucide-react';
export interface StrategyTemplateItem {
  id: string;
  name: string;
  code: string;
}

interface Props {
  open: boolean;
  readOnly: boolean;
  overwriteId: string | null;
  code: string;
  templates: StrategyTemplateItem[];
  dryRunResult: { ok: boolean; message: string } | null;
  busy: boolean;
  onClose: () => void;
  onChangeCode: (code: string) => void;
  onSelectTemplate: (code: string) => void;
  onUploadPyFile: (e: React.ChangeEvent<HTMLInputElement>) => void;
  onDryRun: () => void;
  onSave: () => void;
}

export const CustomStrategyModal: React.FC<Props> = ({
  open,
  readOnly,
  overwriteId,
  code,
  templates,
  dryRunResult,
  busy,
  onClose,
  onChangeCode,
  onSelectTemplate,
  onUploadPyFile,
  onDryRun,
  onSave,
}) => {
  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-xs">
      <div className="w-full max-w-4xl rounded-2xl border border-slate-800 bg-[#0b101b] shadow-2xl flex flex-col max-h-[90vh] overflow-hidden">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
          <div>
            <h3 className="text-sm font-bold text-white">
              {readOnly
                ? 'Yerleşik Strateji Kaynak Kodu (Salt Okunur)'
                : overwriteId
                  ? `Özel Stratejiyi Düzenle (${overwriteId})`
                  : 'Yeni Modüler Strateji Ekle (BaseStrategy)'}
            </h3>
            <p className="text-[11px] text-slate-400">
              Kaydetmeden önce otomatik AST sözdizimi ve 230 sentetik mumla dry-run doğrulaması yapılır.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {!readOnly && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/70 bg-[#080d17] px-5 py-2.5">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[11px] text-slate-400 mr-1">Şablon:</span>
              {templates.map((tpl) => (
                <button
                  key={tpl.id}
                  type="button"
                  onClick={() => onSelectTemplate(tpl.code)}
                  className="rounded-md border border-slate-800 bg-[#0d1320] px-2.5 py-1 text-[11px] text-slate-300 hover:border-blue-500 hover:text-white"
                >
                  {tpl.name}
                </button>
              ))}
            </div>

            <label className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] text-blue-300 hover:border-blue-500 cursor-pointer">
              <Upload className="h-3.5 w-3.5" />
              .py Dosyası Yükle
              <input type="file" accept=".py" onChange={onUploadPyFile} className="hidden" />
            </label>
          </div>
        )}

        <div className="flex-1 overflow-auto p-4">
          <textarea
            value={code}
            readOnly={readOnly}
            onChange={(e) => onChangeCode(e.target.value)}
            spellCheck={false}
            className="w-full h-[420px] rounded-xl border border-slate-800 bg-[#060910] p-3.5 font-num text-xs text-slate-200 leading-relaxed focus:border-blue-500 focus:outline-none resize-none"
          />

          {dryRunResult && (
            <div
              className={`mt-3 rounded-lg border px-3.5 py-2 text-xs flex items-center gap-2 ${
                dryRunResult.ok
                  ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                  : 'border-rose-500/40 bg-rose-500/10 text-rose-300'
              }`}
            >
              {dryRunResult.ok && <CheckCircle2 className="h-4 w-4 shrink-0" />}
              <span>{dryRunResult.message}</span>
            </div>
          )}
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-slate-800 px-5 py-3">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-slate-800 px-3.5 py-1.5 text-xs text-slate-400 hover:text-white"
          >
            Kapat
          </button>
          {!readOnly && (
            <>
              <button
                type="button"
                onClick={onDryRun}
                disabled={busy}
                className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-500/40 bg-cyan-500/10 px-3.5 py-1.5 text-xs font-medium text-cyan-300 hover:bg-cyan-500/20 disabled:opacity-50"
              >
                <FlaskConical className="h-3.5 w-3.5" />
                Doğrula (Dry-Run)
              </button>
              <button
                type="button"
                onClick={onSave}
                disabled={busy}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
              >
                <Save className="h-3.5 w-3.5" />
                Kaydet &amp; Sisteme Ekle
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
