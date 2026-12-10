import React from 'react';
import type { StrategyField } from '../types';

interface Props {
  fields: StrategyField[];
  values: Record<string, unknown>;
  onChange: (next: Record<string, unknown>) => void;
  compact?: boolean;
}

export const DynamicParamsForm: React.FC<Props> = ({ fields, values, onChange, compact = false }) => {
  const setVal = (name: string, val: unknown) => {
    onChange({ ...values, [name]: val });
  };

  return (
    <div className={compact ? 'grid grid-cols-2 gap-2' : 'grid grid-cols-1 sm:grid-cols-2 gap-3'}>
      {fields.map((f) => {
        const val = values[f.name] ?? f.default;

        if (f.type === 'boolean') {
          return (
            <label
              key={f.name}
              className="flex items-center justify-between gap-2 rounded-lg border border-slate-800 bg-[#0b101b] px-3 py-2 cursor-pointer"
              title={f.description}
            >
              <span className="text-xs text-slate-300">{f.title}</span>
              <input
                type="checkbox"
                checked={Boolean(val)}
                onChange={(e) => setVal(f.name, e.target.checked)}
                className="h-4 w-4 accent-blue-500 rounded"
              />
            </label>
          );
        }

        if (f.enum && f.enum.length > 0) {
          return (
            <div key={f.name} className="flex flex-col gap-1" title={f.description}>
              <label className="text-[11px] text-slate-400">{f.title}</label>
              <select
                value={String(val ?? f.enum[0])}
                onChange={(e) => setVal(f.name, e.target.value)}
                className="rounded-lg border border-slate-800 bg-[#0b101b] px-2.5 py-1.5 text-xs text-slate-100 focus:border-blue-500 focus:outline-none"
              >
                {f.enum.map((opt) => (
                  <option key={opt} value={opt}>
                    {opt}
                  </option>
                ))}
              </select>
            </div>
          );
        }

        const isInt = f.type === 'integer';
        return (
          <div key={f.name} className="flex flex-col gap-1" title={f.description}>
            <label className="text-[11px] text-slate-400">{f.title}</label>
            <input
              type="number"
              step={isInt ? 1 : 0.05}
              min={f.minimum ?? undefined}
              max={f.maximum ?? undefined}
              value={val === undefined || val === null ? '' : String(val)}
              onChange={(e) => {
                const raw = e.target.value;
                if (raw === '') return;
                const num = isInt ? parseInt(raw, 10) : parseFloat(raw);
                if (!Number.isNaN(num)) setVal(f.name, num);
              }}
              className="font-num rounded-lg border border-slate-800 bg-[#0b101b] px-2.5 py-1.5 text-xs text-slate-100 focus:border-blue-500 focus:outline-none"
            />
          </div>
        );
      })}
    </div>
  );
};
