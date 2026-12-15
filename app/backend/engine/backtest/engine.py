"""BacktestEngine: tekli/çoklu sembol ve çoklu zaman dilimli backtest orkestratörü."""

from __future__ import annotations

import asyncio
import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from app.backend.common.instruments import infer_instrument_spec, normalize_symbol
from app.backend.common.types import BacktestRequest, OHLCVBar, StrategyRiskConfig
from app.backend.engine.backtest.metrics import _aggregate_multi_symbol_strategy, _parse_date_opt
from app.backend.engine.backtest.signals import _CausalPrecomputeCache
from app.backend.engine.backtest.simulator import (
    _empty_strategy_result,
    _simulate_single_strategy,
    _warmup_timedelta,
)
from app.backend.engine.chart_overlays import build_strategy_chart_bundle
from app.backend.engine.news_calendar import EconomicCalendarService
from app.backend.engine.settings_service import StrategySettingsService
from app.backend.engine.smc_causal import (
    build_smc_confluence_overlay_lines,
    closed_only_bars,
    compute_smc_overlays,
)
from app.backend.providers.router import MarketDataRouter
from app.backend.storage.db import DatabaseManager
from app.backend.strategies.registry import StrategyRegistry
from app.backend.strategies.rsi2_ma200 import build_ma_overlay_lines


class BacktestEngine:
    def __init__(
        self,
        router: MarketDataRouter,
        registry: StrategyRegistry,
        db: DatabaseManager,
        news_guard: EconomicCalendarService | None = None,
        settings: StrategySettingsService | None = None,
    ) -> None:
        self.router = router
        self.registry = registry
        self.db = db
        self.news_guard = news_guard or EconomicCalendarService()
        self.settings = settings or StrategySettingsService(db=db, registry=registry, news_guard=self.news_guard)

    async def _load_dataset_for_tf(
        self,
        req: BacktestRequest,
        tf: str,
        eval_start_dt: datetime | None,
        eval_end_dt: datetime | None,
    ) -> tuple[list[OHLCVBar], str, dict[str, Any] | None, float | None]:
        archive_meta: dict[str, Any] | None = None
        eval_start_ts: float | None = None

        if req.source == "archive":
            # Isınma tamponu (örn. 1D 200MA için dönem başından önce ekstra 365 takvim günü)
            pad = _warmup_timedelta(tf)
            if eval_start_dt is not None:
                load_start = eval_start_dt - pad
                eval_start_ts = eval_start_dt.timestamp()
            else:
                load_start = None

            bars, archive_meta = await self.router.archive.load_bars(
                symbol=req.symbol,
                timeframe=tf,
                years=int(math.ceil(req.years)) if req.years >= 1 else 1,
                start_date=load_start,
                end_date=eval_end_dt,
                auto_sync=True,
                stitch_live=True,
                session_align=req.candle_align,
            )
            if bars and eval_start_ts is not None and bars[-1].timestamp.timestamp() <= eval_start_ts:
                eval_start_ts = bars[-1].timestamp.timestamp() - req.years * 365.25 * 86400
            if bars and eval_start_ts is None and not req.start_date:
                # Yıllık aralık son mumdan geriye doğru sabitlenir; önceki mumlar ısınma tamponu olur
                cutoff = bars[-1].timestamp.timestamp() - req.years * 365.25 * 86400
                if bars[0].timestamp.timestamp() < cutoff:
                    eval_start_ts = cutoff
            used_source = str(archive_meta["source"])
        else:
            bars, used_source = await self.router.get_bars(
                symbol=req.symbol,
                timeframe=tf,
                limit=req.limit,
                closed_only=True,
                source=req.source,
                csv_name=req.csv_name,
                cache_ttl_seconds=0.0,
            )

        bars = closed_only_bars(bars)
        return bars, used_source, archive_meta, eval_start_ts

    async def _run_for_symbol(
        self,
        req: BacktestRequest,
        valid_sids: list[str],
        tf_groups: dict[str, list[str]],
        req_start_dt: datetime | None,
        req_end_dt: datetime | None,
    ) -> dict[str, Any]:
        datasets: dict[str, tuple[list[OHLCVBar], str, dict[str, Any] | None, float | None]] = {}
        for tf in tf_groups:
            datasets[tf] = await self._load_dataset_for_tf(req, tf, req_start_dt, req_end_dt)

        ready_tfs = [tf for tf, (b, _, _, _) in datasets.items() if len(b) >= 60]
        if not ready_tfs:
            max_len = max((len(b) for b, _, _, _ in datasets.values()), default=0)
            raise ValueError(
                f"{normalize_symbol(req.symbol)} için yeterli mum yok ({max_len} mum bulundu, en az 60 gerekli)"
            )

        def _execute_all():
            results_by_sid: dict[str, dict[str, Any]] = {}
            timeframe_charts: dict[str, dict[str, Any]] = {}
            norm_sym = normalize_symbol(req.symbol)

            for tf, grp_sids in tf_groups.items():
                bars, _, _, eval_start_ts = datasets[tf]
                if len(bars) < 60:
                    warn = f"{tf.upper()} zaman diliminde yeterli mum yok ({len(bars)}/60)"
                    for sid in grp_sids:
                        strat = self.registry.get(sid)
                        if strat is None:
                            continue
                        params = self.settings.get_effective_params(sid, req.strategy_params.get(sid))
                        rcfg = self.settings.get_effective_risk_config(sid, req.strategy_risk.get(sid))
                        results_by_sid[sid] = _empty_strategy_result(
                            strat,
                            params,
                            req.initial_balance,
                            tf,
                            warn,
                            bars_count=len(bars),
                            risk_config=rcfg,
                            fallback_tp_r=req.tp_r_multiple,
                        )
                    continue

                cache = _CausalPrecomputeCache(bars)
                chart_slice = bars[-min(len(bars), 1200) :]
                min_chart_t = int(chart_slice[0].timestamp.timestamp()) if chart_slice else None
                ov_src_bars = bars[-min(len(bars), 1500) :]
                ov_smc_cache: dict[tuple[int, bool], dict[str, Any]] = {}
                first_group_ov: dict[str, Any] | None = None

                for sid in grp_sids:
                    strat = self.registry.get(sid)
                    if strat is None:
                        continue
                    params = self.settings.get_effective_params(sid, req.strategy_params.get(sid))
                    rcfg = self.settings.get_effective_risk_config(sid, req.strategy_risk.get(sid))
                    res_item = _simulate_single_strategy(
                        bars,
                        strat,
                        req,
                        params,
                        cache,
                        news_guard=self.news_guard,
                        timeframe=tf,
                        eval_start_ts=eval_start_ts,
                        risk_config=rcfg,
                    )
                    # Canlı Kokpit ile birebir aynı tek kaynaklı overlay hattı
                    eff_tp_r = float(rcfg.tp_value or req.tp_r_multiple) if rcfg.tp_mode == "rr" else req.tp_r_multiple
                    _, strat_ov = build_strategy_chart_bundle(
                        strat,
                        symbol=norm_sym,
                        timeframe=tf,
                        bars=ov_src_bars,
                        tp_r_multiple=eff_tp_r,
                        params=params,
                        smc_cache=ov_smc_cache,
                        visible_start_time=min_chart_t,
                    )
                    res_item["overlays"] = strat_ov
                    if first_group_ov is None:
                        first_group_ov = strat_ov
                    results_by_sid[sid] = res_item

                eval_bars = (
                    [b for b in bars if b.timestamp.timestamp() >= eval_start_ts]
                    if eval_start_ts is not None
                    else bars
                )
                first_b = eval_bars[0] if eval_bars else bars[0]
                last_b = eval_bars[-1] if eval_bars else bars[-1]
                cov = round(max(0, (last_b.timestamp - first_b.timestamp).days) / 365.25, 2)
                timeframe_charts[tf] = {
                    "timeframe": tf,
                    "bars_count": len(eval_bars),
                    "total_bars_with_warmup": len(bars),
                    "warmup_bars": len(bars) - len(eval_bars),
                    "coverage_years": cov,
                    "start_time": first_b.timestamp.isoformat(),
                    "end_time": last_b.timestamp.isoformat(),
                    "bars": [b.to_chart_dict() for b in chart_slice],
                    "overlays": first_group_ov or {},
                }

            ordered_results = [results_by_sid[sid] for sid in valid_sids if sid in results_by_sid]
            return ordered_results, timeframe_charts

        strategy_results, timeframe_charts = await asyncio.to_thread(_execute_all)
        primary_tf = next(
            (r["timeframe"] for r in strategy_results if r["timeframe"] in timeframe_charts),
            ready_tfs[0],
        )
        primary_bars, used_source, archive_meta, _ = datasets[primary_tf]
        return {
            "symbol": normalize_symbol(req.symbol),
            "strategy_results": strategy_results,
            "timeframe_charts": timeframe_charts,
            "primary_tf": primary_tf,
            "primary_bars": primary_bars,
            "used_source": used_source,
            "archive_meta": archive_meta,
        }

    async def run(self, req: BacktestRequest) -> dict[str, Any]:
        valid_sids = [sid for sid in req.strategy_ids if self.registry.get(sid) is not None]
        if not valid_sids:
            raise ValueError("Geçerli strateji seçilmedi")

        raw_symbols = req.symbols if (req.symbols and len(req.symbols) > 0) else [req.symbol]
        eff_symbols = list(dict.fromkeys(normalize_symbol(s) for s in raw_symbols if str(s).strip()))
        if not eff_symbols:
            eff_symbols = [normalize_symbol(req.symbol)]
        if req.source == "csv" and len(eff_symbols) > 1:
            eff_symbols = [eff_symbols[0]]
        is_multi = len(eff_symbols) > 1

        effective_mode = (
            "strategy_default"
            if (req.timeframe_mode == "strategy_default" or req.timeframe.lower() == "auto")
            else "fixed"
        )
        timeframe_note: str | None = None

        # Her stratejinin hedef zaman dilimini belirle
        strat_tf_map: dict[str, str] = {}
        if effective_mode == "strategy_default":
            if req.source == "csv":
                fallback_tf = "15m" if req.timeframe.lower() == "auto" else req.timeframe.lower()
                for sid in valid_sids:
                    strat_tf_map[sid] = fallback_tf
                timeframe_note = (
                    f"Yerel CSV dosyası tek zaman dilimi içerdiği için tüm stratejiler {fallback_tf.upper()} ile koşuldu."
                )
            else:
                for sid in valid_sids:
                    strat_tf_map[sid] = self.settings.get_effective_timeframe(sid).lower()
                if req.source != "archive" and len(set(strat_tf_map.values())) > 1:
                    timeframe_note = (
                        "Canlı geçmiş (limit bazlı) farklı zaman dilimlerinde farklı tarih aralığı kapsar; "
                        "eşit tarih aralığında karşılaştırma için 'Tarihsel Arşiv (4 Yıl)' önerilir."
                    )
        else:
            fixed_tf = req.timeframe.lower()
            for sid in valid_sids:
                strat_tf_map[sid] = fixed_tf

        tf_groups: dict[str, list[str]] = {}
        for sid in valid_sids:
            tf_groups.setdefault(strat_tf_map[sid], []).append(sid)

        # Arşiv kaynağında tüm TF grupları için birebir aynı takvim penceresi
        req_start_dt = _parse_date_opt(req.start_date)
        req_end_dt = _parse_date_opt(req.end_date)
        if req.source == "archive" and req_start_dt is None:
            anchor_end = req_end_dt or datetime.now(timezone.utc)
            req_start_dt = anchor_end - timedelta(days=req.years * 365.25)

        if not is_multi:
            single_req = req.model_copy(update={"symbol": eff_symbols[0], "symbols": None})
            sym_run = await self._run_for_symbol(single_req, valid_sids, tf_groups, req_start_dt, req_end_dt)
            strategy_results = sym_run["strategy_results"]
            timeframe_charts = sym_run["timeframe_charts"]
            primary_tf = sym_run["primary_tf"]
            primary_bars = sym_run["primary_bars"]
            used_source = sym_run["used_source"]
            archive_meta = sym_run["archive_meta"]
            primary_symbol = eff_symbols[0]
            display_symbol = primary_symbol
        else:
            per_symbol_runs: list[dict[str, Any]] = []
            per_sid_bucket: dict[str, list[tuple[str, dict[str, Any]]]] = {sid: [] for sid in valid_sids}
            symbol_errors: list[str] = []

            for sym in eff_symbols:
                sub_req = req.model_copy(update={"symbol": sym, "symbols": None})
                try:
                    sym_run = await self._run_for_symbol(sub_req, valid_sids, tf_groups, req_start_dt, req_end_dt)
                    per_symbol_runs.append(sym_run)
                    for r in sym_run["strategy_results"]:
                        per_sid_bucket[r["strategy_id"]].append((sym, r))
                except ValueError as exc:
                    symbol_errors.append(str(exc))
                    for sid in valid_sids:
                        strat = self.registry.get(sid)
                        if strat is None:
                            continue
                        params = self.settings.get_effective_params(sid, req.strategy_params.get(sid))
                        per_sid_bucket[sid].append(
                            (sym, _empty_strategy_result(strat, params, req.initial_balance, strat_tf_map[sid], str(exc)))
                        )

            if not per_symbol_runs:
                raise ValueError(" · ".join(symbol_errors) or "Seçili paritelerde yeterli mum verisi yok")

            strategy_results = [
                _aggregate_multi_symbol_strategy(per_sid_bucket[sid], req.initial_balance)
                for sid in valid_sids
                if per_sid_bucket.get(sid)
            ]
            lead_run = per_symbol_runs[0]
            timeframe_charts = lead_run["timeframe_charts"]
            primary_tf = lead_run["primary_tf"]
            primary_bars = lead_run["primary_bars"]
            used_source = lead_run["used_source"]
            archive_meta = lead_run["archive_meta"]
            primary_symbol = lead_run["symbol"]
            display_symbol = (
                ", ".join(eff_symbols)
                if len(eff_symbols) <= 3
                else f"{eff_symbols[0]} +{len(eff_symbols) - 1} Parite"
            )

        if not strategy_results:
            raise ValueError("Geçerli strateji seçilmedi")

        primary_chart = timeframe_charts[primary_tf]
        unique_tfs = list(tf_groups.keys())
        display_tf = primary_tf if len(unique_tfs) == 1 else "auto"

        run_id = f"BT-{uuid.uuid4().hex[:10].upper()}"
        for r in strategy_results:
            sid = r["strategy_id"]
            r_tf = r["timeframe"]
            for tr in r.get("trades") or []:
                tr["trade_uid"] = f"{run_id}:{sid}:{tr['id']}"
                if not tr.get("timeframe"):
                    tr["timeframe"] = r_tf
                tr.setdefault("tags", [])
                tr.setdefault("note", "")

        summary_list = [
            {
                "strategy_id": r["strategy_id"],
                "strategy_name": r["strategy_name"],
                "timeframe": r["timeframe"],
                "sl_tp_label": r.get("sl_tp_label"),
                "bars_count": r["bars_count"],
                "warning": r.get("warning"),
                **r["metrics"],
            }
            for r in strategy_results
        ]

        nonzero_vol_pct = (
            round((sum(1 for b in primary_bars if b.volume > 0) / len(primary_bars)) * 100.0, 1)
            if primary_bars
            else 0.0
        )

        primary_overlays = strategy_results[0].get("overlays") or primary_chart["overlays"]
        result = {
            "run_id": run_id,
            "symbol": display_symbol,
            "primary_symbol": primary_symbol,
            "symbols": eff_symbols,
            "is_multi_symbol": is_multi,
            "timeframe": display_tf,
            "primary_timeframe": primary_tf,
            "timeframe_mode": effective_mode,
            "timeframes_used": unique_tfs,
            "timeframe_note": timeframe_note,
            "source": used_source,
            "bars_count": primary_chart["bars_count"],
            "coverage_years": primary_chart["coverage_years"],
            "start_time": primary_chart["start_time"],
            "end_time": primary_chart["end_time"],
            "bars": primary_chart["bars"],
            "overlays": primary_overlays,
            "timeframe_charts": timeframe_charts,
            "comparison": summary_list,
            "results": strategy_results,
            "run_tags": [],
            "archive_meta": archive_meta,
            "data_health": {
                "volume_coverage_pct": nonzero_vol_pct,
                "volume_source": "m1_activity_volume" if "histdata" in used_source else "provider_volume",
                "price_basis": (
                    archive_meta.get("price_basis")
                    if archive_meta
                    else ("MID (ScoreCM)" if used_source == "biquote" else "LAST (Yahoo)" if used_source == "yahoo" else "CSV")
                ),
                "candle_align": archive_meta.get("candle_align", req.candle_align) if archive_meta else "utc",
                "stitch_gap_days": archive_meta.get("stitch_gap_days", 0.0) if archive_meta else 0.0,
                "gap_warning": archive_meta.get("gap_warning") if archive_meta else None,
                "spread_mode": "dynamic_session_spread" if req.use_dynamic_spread else "fixed_slippage",
                "news_calendar_status": self.news_guard.status(),
                "news_shield_active": bool(req.use_news_shield and self.news_guard.status()["ready"]),
                "killzone_only": req.killzone_only,
            },
        }

        self.db.save_backtest_run(
            run_id=run_id,
            symbol=display_symbol,
            timeframe=display_tf,
            source=used_source,
            strategies=[r["strategy_id"] for r in strategy_results],
            request_payload=req.model_dump(),
            summary_payload={
                "comparison": summary_list,
                "coverage_years": result["coverage_years"],
                "timeframes_used": unique_tfs,
                "symbols": eff_symbols,
            },
            result_payload=result,
        )
        return result

    async def build_trade_dossier(
        self,
        trade_uid: str,
        bars_before: int = 25,
        bars_after: int = 10,
    ) -> dict[str, Any]:
        """Unik trade_uid için yapay zekaya doğrudan verilebilecek tam analiz paketi + Türkçe prompt üretir."""
        found = self.db.find_backtest_trade_by_uid(trade_uid)
        if found is None:
            raise KeyError(f"İşlem bulunamadı: {trade_uid}")
        run_data, strat_res, trade = found
        run_id = str(run_data["run_id"])
        sid = str(strat_res["strategy_id"])
        sym = normalize_symbol(str(trade.get("symbol") or run_data.get("primary_symbol") or run_data["symbol"]))
        tf = str(trade.get("timeframe") or strat_res.get("timeframe") or run_data.get("primary_timeframe") or "1h").lower()
        entry_t = int(trade["entry_time"])
        exit_t = int(trade["exit_time"])
        align = str((run_data.get("data_health") or {}).get("candle_align") or "ny_close")
        tf_sec = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400}.get(tf, 3600)

        # Giriş öncesi 220 mumluk ısınma + [entry - bars_before .. exit + bars_after] penceresi
        pad_start = datetime.fromtimestamp(entry_t - tf_sec * (bars_before + 220), tz=timezone.utc)
        win_start_t = entry_t - tf_sec * bars_before
        win_end_dt = datetime.fromtimestamp(exit_t + tf_sec * bars_after, tz=timezone.utc)

        bars_padded: list[OHLCVBar] = []
        try:
            bars_padded, _ = await self.router.archive.load_bars(
                symbol=sym,
                timeframe=tf,
                start_date=pad_start,
                end_date=win_end_dt,
                auto_sync=False,
                stitch_live=True,
                session_align="utc" if align == "utc" else "ny_close",
            )
        except Exception:
            bars_padded = []

        if not bars_padded:
            # CSV veya arşiv dışı koşularda kayıtlı grafik mumlarından faydalan
            tf_chart = (run_data.get("timeframe_charts") or {}).get(tf) or {}
            raw_bars = tf_chart.get("bars") or run_data.get("bars") or []
            bars_padded = [
                OHLCVBar(
                    symbol=sym,
                    timeframe=tf,
                    timestamp=datetime.fromtimestamp(int(b["time"]), tz=timezone.utc),
                    open=float(b["open"]),
                    high=float(b["high"]),
                    low=float(b["low"]),
                    close=float(b["close"]),
                    volume=float(b.get("volume", 0.0)),
                )
                for b in raw_bars
            ]

        strat = self.registry.get(sid)
        params = dict(strat_res.get("params") or {})
        req_payload = self.db.get_backtest_request(run_id) or {}
        tp_r_mult = float(req_payload.get("tp_r_multiple", 2.0) or 2.0)

        # Giriş anındaki causal kurulum anatomisi (Canlı Kokpit ile birebir aynı kaynak!)
        entry_decision = None
        entry_overlays: dict[str, Any] = {}
        if strat is not None and bars_padded:
            # Giriş sonraki mumun açılışında olduğu için karar bir önceki kapanmış mumun kapanışında (live_price=None) verilir
            entry_decision, entry_overlays = await asyncio.to_thread(
                build_strategy_chart_bundle,
                strat,
                symbol=sym,
                timeframe=tf,
                bars=bars_padded,
                live_price=None,
                tp_r_multiple=tp_r_mult,
                params=params,
                cutoff_time=entry_t - 1,
                visible_start_time=win_start_t,
            )

        context_bars = [
            b
            for b in bars_padded
            if win_start_t <= int(b.timestamp.timestamp()) <= int(win_end_dt.timestamp())
        ]
        # Prompt'un çok uzamaması için en fazla 65 mum özetle
        if len(context_bars) > 65:
            step = max(1, len(context_bars) // 65)
            sampled_bars = context_bars[::step]
            if context_bars[-1] not in sampled_bars:
                sampled_bars.append(context_bars[-1])
            context_bars = sampled_bars

        spec = infer_instrument_spec(sym)
        entry_iso = datetime.fromtimestamp(entry_t, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        exit_iso = datetime.fromtimestamp(exit_t, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        dur_hours = round(max(0, exit_t - entry_t) / 3600.0, 2)
        risk_pts = abs(float(trade["entry_price"]) - float(trade["stop_loss"]))
        reward_pts = abs(float(trade["take_profit"]) - float(trade["entry_price"]))
        planned_rr = round(reward_pts / risk_pts, 2) if risk_pts > 0 else 0.0

        anatomy_summary = {
            "decision_stage": entry_decision.stage_code if entry_decision else None,
            "decision_score": entry_decision.score if entry_decision else None,
            "decision_reason": entry_decision.reason if entry_decision else trade.get("reason"),
            "checklist": entry_decision.checklist if entry_decision else [],
            "primary_fvgs": [f for f in (entry_overlays.get("fvgs") or []) if f.get("role") == "primary"],
            "primary_obs": [o for o in (entry_overlays.get("obs") or []) if o.get("role") == "primary"],
            "primary_bos_choch": [b for b in (entry_overlays.get("bos_choch") or []) if b.get("role") == "primary"],
            "primary_liquidity": [l for l in (entry_overlays.get("liquidity") or []) if l.get("role") == "primary"],
        }

        dossier = {
            "trade_uid": trade["trade_uid"],
            "run_id": run_id,
            "symbol": sym,
            "timeframe": tf,
            "strategy_id": sid,
            "strategy_name": strat_res["strategy_name"],
            "sl_tp_policy": strat_res.get("sl_tp_label") or f"Yapısal / {tp_r_mult:g}R",
            "strategy_params": params,
            "trade": {
                **trade,
                "entry_time_utc": entry_iso,
                "exit_time_utc": exit_iso,
                "duration_hours": dur_hours,
                "planned_rr": planned_rr,
                "risk_pips": round(risk_pts / spec.pip_size, 1) if spec.pip_size > 0 else 0.0,
            },
            "anatomy": anatomy_summary,
            "tags": list(trade.get("tags") or []),
            "note": str(trade.get("note") or ""),
            "ohlcv_window": [
                {
                    "time_utc": b.timestamp.strftime("%Y-%m-%d %H:%M"),
                    "o": round(b.open, spec.digits),
                    "h": round(b.high, spec.digits),
                    "l": round(b.low, spec.digits),
                    "c": round(b.close, spec.digits),
                    "v": round(b.volume, 1),
                }
                for b in context_bars
            ],
        }

        # Hazır Türkçe AI Analiz Promptu
        checklist_md = "\n".join(
            f"- [{'✓' if c.get('ok') else '✗'}] {c.get('step')}: {c.get('detail')}"
            for c in (anatomy_summary["checklist"] or [])
        ) or "- (Kontrol listesi kaydı yok)"
        bars_md = "\n".join(
            f"| {r['time_utc']} | {r['o']} | {r['h']} | {r['l']} | {r['c']} | {r['v']} |"
            for r in dossier["ohlcv_window"]
        )
        tags_txt = ", ".join(dossier["tags"]) if dossier["tags"] else "Yok"
        note_txt = dossier["note"] if dossier["note"] else "Yok"
        ai_prompt = (
            f"# Backtest İşlem Analizi — `{trade['trade_uid']}`\n\n"
            f"Aşağıdaki işlemi bir kantitatif strateji uzmanı gibi derinlemesine analiz et.\n\n"
            f"## 1. İşlem Özeti\n"
            f"- **Unik Kimlik:** `{trade['trade_uid']}`\n"
            f"- **Enstrüman / Zaman Dilimi:** `{sym}` · `{tf.upper()}`\n"
            f"- **Strateji:** {strat_res['strategy_name']} (`{sid}`)\n"
            f"- **SL / TP Politikası:** {dossier['sl_tp_policy']}\n"
            f"- **Yön & Sonuç:** `{trade['direction']}` → `{trade['exit_reason']}` | Net PnL: `${trade['pnl']}` ({trade['r_multiple']}R) | Brüt: `${trade.get('gross_pnl', trade['pnl'])}` · Komisyon: `${trade.get('fee', 0)}`\n"
            f"- **Fiyatlar:** Giriş `{trade['entry_price']}` → Çıkış `{trade['exit_price']}` | SL `{trade['stop_loss']}` | TP `{trade['take_profit']}` (Planlanan `{planned_rr}R`, Risk `{dossier['trade']['risk_pips']} pip`)\n"
            f"- **Zaman:** {entry_iso} → {exit_iso} ({dur_hours} saat · {trade.get('hold_bars', '-')} mum)\n"
            f"- **MFE / MAE:** En iyi `+{trade.get('mfe_r', '-')}R` / En kötü `{trade.get('mae_r', '-')}R`\n"
            f"- **Giriş Gerekçesi:** {trade.get('reason')}\n"
            f"- **Kullanıcı Etiketleri:** {tags_txt} | **Not:** {note_txt}\n\n"
            f"## 2. Strateji Parametreleri\n"
            f"```json\n{__import__('json').dumps(params, ensure_ascii=False, indent=2)}\n```\n\n"
            f"## 3. Giriş Anı Kurulum Kontrol Listesi\n"
            f"{checklist_md}\n\n"
            f"## 4. Çevre OHLCV Mumları ({len(dossier['ohlcv_window'])} mum · {tf.upper()})\n"
            f"| Zaman (UTC) | Open | High | Low | Close | Vol |\n"
            f"|---|---:|---:|---:|---:|---:|\n"
            f"{bars_md}\n\n"
            f"## 5. Senden Beklenen Analiz\n"
            f"1. Giriş zamanlaması ve yapısal bağlam doğru muydu?\n"
            f"2. SL/TP yerleşimi MFE (`+{trade.get('mfe_r', '-')}R`) ve MAE (`{trade.get('mae_r', '-')}R`) ışığında optimal miydi?\n"
            f"3. Bu işlem kazanan/kaybeden olarak strateji kurallarında hangi somut iyileştirmeye işaret ediyor?\n"
        )

        return {
            "dossier": dossier,
            "ai_prompt": ai_prompt,
            "run_id": run_id,
            "strategy_id": sid,
            "trade_id": int(trade["id"]),
        }
