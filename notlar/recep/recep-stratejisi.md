---
id: note_20261217204454_9d647f
title: Recep Stratejisi
category: Recep
tags: []
pinned: false
created_at: '2026-12-17T20:44:54+00:00'
updated_at: '2026-12-17T20:45:02+00:00'
---

*Adım Adım Metodoloji*

*Faz 1 — Üst Zaman Diliminde (1H / 15M) Likidite Alımı (Liquidity Sweep)*

*Seviye Belirleme:* 1H veya 15M grafiğinde belirgin, henüz alınmamış bir önceki tepe (Buy-Side Liquidity — BSL) veya dip (Sell-Side Liquidity — SSL) işaretlenir.

*Süpürme Koşulu (Short):* Fiyat işaretlenen tepe seviyesinin üzerine çıkarak stop emirlerini temizler, ancak seviye üzerinde kalıcı olamayıp (kalıcı gövde kırılımı yapmadan) tekrar seviyenin altına geri döner.

*Süpürme Koşulu (Simetrik Long):* Fiyat işaretlenen dip seviyesinin altına inerek stopları temizler, ancak altında kalıcı olamayıp tekrar seviyenin üzerine geri döner.


*Faz 2 — Alt Zaman Diliminde (5M) Market Kırılımı (MSB / MSS)*

*Likidite alımı* gerçekleştiğinde 5M grafiğine geçilir.

*Kırılım Seviyesi (Short):* Likiditeyi alan son yükseliş dalgasının başlangıcındaki dip (swing low) referans seviye olarak işaretlenir. Fiyatın bu seviyenin altında mum kapanışı yapmasıyla düşüş yönlü Market Kırılımı (MSB / MSS) onaylanır.

*Kırılım Seviyesi (Simetrik Long):* Likiditeyi alan son düşüş dalgasının başlangıcındaki tepe (swing high) işaretlenir. Fiyatın bu seviyenin üzerinde mum kapanışı yapmasıyla yükseliş yönlü MSB/MSS onaylanır.


*Faz 3 — İşleme Giriş (Entry)*

*Doğrudan Giriş:* Geri çekilme (Order Block / FVG retesti) beklenmez.
5M MSB/MSS onayını veren mumun kapanış fiyatından doğrudan (Short veya Long) işleme girilir.

*Faz 4 — Stop Loss (SL), Take Profit (TP) ve Risk Yönetimi*

*Stop Loss (SL):*
- *Short* : Likidite alımını yapan en yüksek iğnenin (sweep zirvesinin) hemen üzerine yerleştirilir.
- *Long* : Likidite alımını yapan en düşük iğnenin (sweep dibinin) hemen altına yerleştirilir.
*Take Profit (TP):*
* Karşı yöndeki belirgin hedef likidite / yapı bölgesine (Short için aşağıdaki destek/dip likiditesi, Long için yukarıdaki direnç/tepe likiditesi) yerleştirilir.
*Risk / Ödül Oranı (R:R):*
Hedeflenen oran yaklaşık 1 : 2.5'tir.
