import type { TickMarkType, Time } from 'lightweight-charts';

export type ChartTimezoneId = 'Europe/Istanbul' | 'UTC' | 'America/New_York';

export interface TimezoneOption {
  id: ChartTimezoneId;
  shortLabel: string;
  label: string;
}

export const TIMEZONE_OPTIONS: TimezoneOption[] = [
  { id: 'Europe/Istanbul', shortLabel: 'TR (UTC+3)', label: 'İstanbul (UTC+3)' },
  { id: 'UTC', shortLabel: 'UTC+0', label: 'UTC (Evrensel)' },
  { id: 'America/New_York', shortLabel: 'NY (ET)', label: 'New York (EST/EDT)' },
];

const STORAGE_KEY = 'smc_studio_chart_tz';

export function loadSavedTimezone(): ChartTimezoneId {
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY);
    if (saved === 'Europe/Istanbul' || saved === 'UTC' || saved === 'America/New_York') {
      return saved;
    }
  } catch {
    // ignore storage errors
  }
  return 'Europe/Istanbul';
}

export function saveTimezone(tz: ChartTimezoneId): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, tz);
  } catch {
    // ignore storage errors
  }
}

export function getTimezoneShortLabel(tz: ChartTimezoneId): string {
  return TIMEZONE_OPTIONS.find((o) => o.id === tz)?.shortLabel ?? tz;
}

function toDateFromChartTime(time: Time): Date | null {
  if (typeof time === 'number') {
    return new Date(time * 1000);
  }
  if (typeof time === 'string') {
    const d = new Date(time);
    return Number.isNaN(d.getTime()) ? null : d;
  }
  if (time && typeof time === 'object' && 'year' in time) {
    return new Date(Date.UTC(time.year, time.month - 1, time.day));
  }
  return null;
}

/** Lightweight Charts crosshair (imleç) zaman etiketi */
export function formatChartCrosshairTime(time: Time, tz: ChartTimezoneId): string {
  const d = toDateFromChartTime(time);
  if (!d) return '';
  return new Intl.DateTimeFormat('tr-TR', {
    timeZone: tz,
    day: '2-digit',
    month: 'short',
    year: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(d);
}

/** Lightweight Charts alt zaman ekseni (tickMark) etiketi */
export function formatChartTickMark(
  time: Time,
  tickMarkType: TickMarkType,
  tz: ChartTimezoneId
): string {
  const d = toDateFromChartTime(time);
  if (!d) return '';

  // TickMarkType: 0=Year, 1=Month, 2=DayOfMonth, 3=Time, 4=TimeWithSeconds
  switch (tickMarkType) {
    case 0:
      return new Intl.DateTimeFormat('tr-TR', { timeZone: tz, year: 'numeric' }).format(d);
    case 1:
      return new Intl.DateTimeFormat('tr-TR', { timeZone: tz, month: 'short' }).format(d);
    case 2:
      return new Intl.DateTimeFormat('tr-TR', {
        timeZone: tz,
        day: '2-digit',
        month: 'short',
      }).format(d);
    case 4:
      return new Intl.DateTimeFormat('tr-TR', {
        timeZone: tz,
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false,
      }).format(d);
    case 3:
    default:
      return new Intl.DateTimeFormat('tr-TR', {
        timeZone: tz,
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      }).format(d);
  }
}

/** Tablolar ve işlem geçmişi için seçili saat diliminde tutarlı tarih-saat formatı */
export function formatDateTimeInTz(
  epochSecOrIso: number | string,
  tz: ChartTimezoneId
): string {
  const d =
    typeof epochSecOrIso === 'number' ? new Date(epochSecOrIso * 1000) : new Date(epochSecOrIso);
  if (Number.isNaN(d.getTime())) return '—';
  const parts = new Intl.DateTimeFormat('sv-SE', {
    timeZone: tz,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(d);
  return parts;
}

export function formatTimeInTz(
  epochSecOrIso: number | string,
  tz: ChartTimezoneId
): string {
  const d =
    typeof epochSecOrIso === 'number' ? new Date(epochSecOrIso * 1000) : new Date(epochSecOrIso);
  if (Number.isNaN(d.getTime())) return '—';
  return new Intl.DateTimeFormat('tr-TR', {
    timeZone: tz,
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  }).format(d);
}
