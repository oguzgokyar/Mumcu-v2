import type { SignalInspectKind } from '../types';

export type TabId =
  | 'live'
  | 'signals'
  | 'scanner'
  | 'strategies'
  | 'autopilot'
  | 'backtest'
  | 'settings';

export interface AppRouteState {
  tab: TabId;
  // Canlı Takip
  symbol?: string;
  timeframe?: string;
  strategyId?: string;
  // Sinyaller Sayfası (Etkin İşlem / Geçmiş İşlem / Sinyal)
  signalKind?: SignalInspectKind;
  signalRef?: string;
  // Çoklu Tarayıcı
  scannerTf?: string;
  // Stratejiler
  strategiesSubTab?: 'catalog' | 'notes' | 'global';
  selectedCatalogStrategyId?: string;
  selectedNoteId?: string;
  // Otopilot
  autopilotSubTab?: 'closed' | 'events';
  // Backtest
  btRunId?: string;
  btStrategyId?: string;
  btTradeId?: number;
  btTradeUid?: string;
  btSymbol?: string;
  btTag?: string;
  btOpenDossier?: boolean;
}

function decodePart(val: string | undefined): string | undefined {
  if (!val) return undefined;
  try {
    return decodeURIComponent(val);
  } catch {
    return val;
  }
}

export function parseLocationRoute(
  pathname: string = window.location.pathname,
  search: string = window.location.search
): AppRouteState {
  const parts = pathname
    .split('/')
    .map((s) => s.trim())
    .filter(Boolean);
  const q = new URLSearchParams(search);
  const root = (parts[0] || '').toLowerCase();

  // /live veya /live/:symbol/:timeframe/:strategyId
  if (!root || root === 'live') {
    return {
      tab: 'live',
      symbol: decodePart(parts[1])?.toUpperCase() || q.get('symbol')?.toUpperCase() || undefined,
      timeframe: decodePart(parts[2])?.toLowerCase() || q.get('tf')?.toLowerCase() || undefined,
      strategyId: decodePart(parts[3]) || q.get('strategy') || undefined,
    };
  }

  // Kısa paylaşım takma adları: /positions/:ref ve /trades/:ref -> Sinyaller sayfası
  if (root === 'positions' && parts[1]) {
    return {
      tab: 'signals',
      signalKind: 'position',
      signalRef: decodePart(parts[1]),
      strategyId: q.get('strategy') || undefined,
      timeframe: q.get('tf')?.toLowerCase() || undefined,
    };
  }
  if (root === 'trades' && parts[1]) {
    return {
      tab: 'signals',
      signalKind: 'trade',
      signalRef: decodePart(parts[1]),
      strategyId: q.get('strategy') || undefined,
      timeframe: q.get('tf')?.toLowerCase() || undefined,
    };
  }

  // /signals, /signals/positions/:ref, /signals/trades/:ref, /signals/items/:ref
  if (root === 'signals') {
    const sub = (parts[1] || '').toLowerCase();
    const ref = decodePart(parts[2]);
    let kind: SignalInspectKind | undefined;
    if (sub === 'positions' && ref) kind = 'position';
    else if (sub === 'trades' && ref) kind = 'trade';
    else if ((sub === 'items' || sub === 'signal') && ref) kind = 'signal';
    else if (parts[1] && !parts[2]) {
      // /signals/SIG-XXXX veya /signals/14
      const single = decodePart(parts[1])!;
      kind = single.toUpperCase().startsWith('SIG-') ? 'signal' : 'trade';
      return {
        tab: 'signals',
        signalKind: kind,
        signalRef: single,
        strategyId: q.get('strategy') || undefined,
        timeframe: q.get('tf')?.toLowerCase() || undefined,
      };
    }
    return {
      tab: 'signals',
      signalKind: kind,
      signalRef: ref,
      strategyId: q.get('strategy') || undefined,
      timeframe: q.get('tf')?.toLowerCase() || undefined,
    };
  }

  // /scanner
  if (root === 'scanner') {
    return {
      tab: 'scanner',
      scannerTf: q.get('tf') || undefined,
    };
  }

  // /strategies, /strategies/notes veya /strategies/global
  if (root === 'strategies') {
    const sub = (parts[1] || '').toLowerCase();
    if (sub === 'notes') {
      return {
        tab: 'strategies',
        strategiesSubTab: 'notes',
        selectedNoteId: decodePart(parts[2]) || q.get('note') || undefined,
      };
    }
    if (sub === 'global') {
      return {
        tab: 'strategies',
        strategiesSubTab: 'global',
      };
    }
    return {
      tab: 'strategies',
      strategiesSubTab: 'catalog',
      selectedCatalogStrategyId:
        (sub ? decodePart(parts[1]) : undefined) || q.get('id') || undefined,
    };
  }

  // /autopilot, /autopilot/events (ve /autopilot/positions/:id, /autopilot/trades/:id yönlendirmesi)
  if (root === 'autopilot') {
    const sub = (parts[1] || '').toLowerCase();
    if (sub === 'positions' && parts[2]) {
      return {
        tab: 'signals',
        signalKind: 'position',
        signalRef: decodePart(parts[2]),
      };
    }
    if (sub === 'trades' && parts[2]) {
      return {
        tab: 'signals',
        signalKind: 'trade',
        signalRef: decodePart(parts[2]),
      };
    }
    return {
      tab: 'autopilot',
      autopilotSubTab: sub === 'events' || q.get('tab') === 'events' ? 'events' : 'closed',
    };
  }

  // /backtest, /backtest/runs/:runId, /backtest/runs/:runId/:strategyId/trades/:tradeId, /backtest/trade/:tradeUid
  if (root === 'backtest') {
    const sub = (parts[1] || '').toLowerCase();
    const openDossier = q.get('dossier') === '1';

    if ((sub === 'trade' || sub === 'trades') && parts[2]) {
      const uid = decodePart(parts[2])!;
      const segs = uid.split(':');
      if (segs.length >= 3) {
        const parsedId = Number(segs[2]);
        return {
          tab: 'backtest',
          btRunId: segs[0],
          btStrategyId: segs[1],
          btTradeId: Number.isFinite(parsedId) ? parsedId : undefined,
          btTradeUid: uid,
          btOpenDossier: openDossier,
        };
      }
      return {
        tab: 'backtest',
        btTradeUid: uid,
        btOpenDossier: openDossier,
      };
    }

    if (sub === 'runs' && parts[2]) {
      const runId = decodePart(parts[2])!;
      // /backtest/runs/:runId/:strategyId/trades/:tradeId
      if (parts[3] && (parts[4] || '').toLowerCase() === 'trades' && parts[5]) {
        const stratId = decodePart(parts[3])!;
        const tId = Number(decodePart(parts[5]));
        return {
          tab: 'backtest',
          btRunId: runId,
          btStrategyId: stratId,
          btTradeId: Number.isFinite(tId) ? tId : undefined,
          btTradeUid: Number.isFinite(tId) ? `${runId}:${stratId}:${tId}` : undefined,
          btSymbol: q.get('symbol') || undefined,
          btTag: q.get('tag') || undefined,
          btOpenDossier: openDossier,
        };
      }
      return {
        tab: 'backtest',
        btRunId: runId,
        btStrategyId: q.get('strategy') || undefined,
        btSymbol: q.get('symbol') || undefined,
        btTag: q.get('tag') || undefined,
        btOpenDossier: openDossier,
      };
    }

    return { tab: 'backtest' };
  }

  if (root === 'settings') {
    return { tab: 'settings' };
  }

  return { tab: 'live' };
}

export function buildLiveUrl(symbol: string, timeframe: string, strategyId: string): string {
  return `/live/${encodeURIComponent(symbol)}/${encodeURIComponent(timeframe.toLowerCase())}/${encodeURIComponent(strategyId)}`;
}

export function buildSignalsUrl(
  kind?: SignalInspectKind,
  ref?: string | number | null,
  opts?: {
    strategyId?: string | null;
    ownStrategyId?: string | null;
    timeframe?: string | null;
    ownTimeframe?: string | null;
  }
): string {
  if (!kind || ref == null || String(ref).trim() === '') {
    return '/signals';
  }
  const seg =
    kind === 'position' ? 'positions' : kind === 'signal' ? 'items' : 'trades';
  const base = `/signals/${seg}/${encodeURIComponent(String(ref))}`;
  const q = new URLSearchParams();
  if (
    opts?.strategyId &&
    opts?.ownStrategyId &&
    opts.strategyId !== opts.ownStrategyId
  ) {
    q.set('strategy', opts.strategyId);
  }
  if (
    opts?.timeframe &&
    opts?.ownTimeframe &&
    opts.timeframe.toLowerCase() !== opts.ownTimeframe.toLowerCase()
  ) {
    q.set('tf', opts.timeframe.toLowerCase());
  }
  const qs = q.toString();
  return qs ? `${base}?${qs}` : base;
}

export function buildAutopilotUrl(subTab: 'closed' | 'events' = 'closed'): string {
  return subTab === 'events' ? '/autopilot/events' : '/autopilot';
}

export function buildStrategiesUrl(
  subTab: 'catalog' | 'notes' | 'global' = 'catalog',
  refId?: string | null
): string {
  if (subTab === 'global') return '/strategies/global';
  if (subTab === 'notes') {
    return refId ? `/strategies/notes?note=${encodeURIComponent(refId)}` : '/strategies/notes';
  }
  if (refId) return `/strategies?id=${encodeURIComponent(refId)}`;
  return '/strategies';
}

export function buildBacktestRunUrl(
  runId: string,
  opts?: { strategyId?: string; symbol?: string; tag?: string }
): string {
  const base = `/backtest/runs/${encodeURIComponent(runId)}`;
  const q = new URLSearchParams();
  if (opts?.strategyId) q.set('strategy', opts.strategyId);
  if (opts?.symbol && opts.symbol !== 'ALL') q.set('symbol', opts.symbol);
  if (opts?.tag && opts.tag !== 'ALL') q.set('tag', opts.tag);
  const qs = q.toString();
  return qs ? `${base}?${qs}` : base;
}

export function buildBacktestTradeUrl(
  runId: string,
  strategyId: string,
  tradeId: number,
  opts?: { symbol?: string; tag?: string }
): string {
  const base = `/backtest/runs/${encodeURIComponent(runId)}/${encodeURIComponent(strategyId)}/trades/${encodeURIComponent(String(tradeId))}`;
  const q = new URLSearchParams();
  if (opts?.symbol && opts.symbol !== 'ALL') q.set('symbol', opts.symbol);
  if (opts?.tag && opts.tag !== 'ALL') q.set('tag', opts.tag);
  const qs = q.toString();
  return qs ? `${base}?${qs}` : base;
}

export function pushUrl(url: string, replace = false): void {
  const current = `${window.location.pathname}${window.location.search}`;
  if (current === url) return;
  if (replace) {
    window.history.replaceState(null, '', url);
  } else {
    window.history.pushState(null, '', url);
  }
}

export async function copyShareUrl(relativeUrl?: string): Promise<string> {
  const rel = relativeUrl || `${window.location.pathname}${window.location.search}`;
  const full = `${window.location.origin}${rel.startsWith('/') ? rel : `/${rel}`}`;
  try {
    await navigator.clipboard.writeText(full);
  } catch {
    // Fallback
  }
  return full;
}
