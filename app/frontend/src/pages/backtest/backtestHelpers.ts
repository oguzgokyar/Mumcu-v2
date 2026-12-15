import type { StrategyRiskConfig } from '../../types';

export const DURATION_PRESETS: Array<{ label: string; years: number }> = [
  { label: '3 Ay', years: 0.25 },
  { label: '6 Ay', years: 0.5 },
  { label: '1 Yıl', years: 1 },
  { label: '2 Yıl', years: 2 },
  { label: '4 Yıl', years: 4 },
];

export const SINYALCI_FIVE = ['XAUUSD', 'EURUSD', 'GBPUSD', 'USDJPY', 'NAS100'];
export const TIMEFRAME_CHOICES = ['5m', '15m', '30m', '1h', '4h', '1d'];

export const DEFAULT_RISK_CFG: StrategyRiskConfig = {
  sl_mode: 'strategy',
  sl_value: null,
  tp_mode: 'rr',
  tp_value: null,
};

export const TAG_COLOR_STYLES: Record<string, string> = {
  blue: 'border-blue-500/40 bg-blue-500/15 text-blue-300',
  emerald: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300',
  rose: 'border-rose-500/40 bg-rose-500/15 text-rose-300',
  amber: 'border-amber-500/40 bg-amber-500/15 text-amber-300',
  purple: 'border-purple-500/40 bg-purple-500/15 text-purple-300',
  cyan: 'border-cyan-500/40 bg-cyan-500/15 text-cyan-300',
};

export const QUICK_TAG_PRESETS: Array<{ name: string; color: string }> = [
  { name: 'Harika Kurulum', color: 'emerald' },
  { name: 'Hatalı Giriş', color: 'rose' },
  { name: 'Erken Stop', color: 'amber' },
  { name: 'Haber / Spike', color: 'purple' },
  { name: 'İncele', color: 'cyan' },
];

export function inferDigits(sym: string): number {
  const s = (sym || '').toUpperCase();
  if (s.includes('JPY')) return 3;
  if (
    s.includes('XAU') ||
    s.includes('XAG') ||
    s.includes('NAS') ||
    s.includes('USTEC') ||
    s.includes('US30') ||
    s.includes('SPX') ||
    s.includes('DE40') ||
    s.includes('UK100') ||
    s.includes('WTI') ||
    s.includes('BRENT')
  ) {
    return 2;
  }
  if (s.length === 6 && /^[A-Z]+$/.test(s)) return 5;
  return 2;
}
