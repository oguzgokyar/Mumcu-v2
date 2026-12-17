---
id: note_20261217204601_2a6fc7
title: Recep Göstergeler
category: Recep
tags: []
pinned: false
created_at: '2026-12-17T20:46:01+00:00'
updated_at: '2026-12-17T20:46:01+00:00'
---

1. Swing (Swing High / Swing Low)
İç yapı geçersizdir: Mevcut ana swing tepe ve dip aralığının içinde kalan tepe/dipler iç yapıdır ve swing sayılmaz. Önceki tepeyi aşmadan içeride oluşan tepe Swing High değildir; önceki dibi kırmadan içeride oluşan dip Swing Low değildir.
Yeni tepe / dip kuralı:
Son tepenin üstünde yeni bir tepe oluşursa o nokta Swing High, o tepeyi yaptıran son dip ise Swing Low'dur.
Son dibin altında yeni bir dip oluşursa o nokta Swing Low, o dibi yaptıran son tepe ise Swing High'dır.
4 mum kuralı: Bir dip veya tepenin swing sayılabilmesi için, o noktayı oluşturan mum 1. mum sayılarak altına/üstüne sarkmadan en az 4 mum (1, 2, 3, 4) geçirmesi gerekir.

2. Sweep (Likidite Alımı)
Geçerli swing şartı: Sweep yalnızca geçerli (dış yapı) swing tepe ve dip bölgelerinde oluşur; iç yapıdaki geçersiz noktalar üzerinde oluşan hareketler sweep değildir.
Ötesine mum gelmeme kuralı: Likidite aldığı belirtilen mumun ötesine (yukarıda likidite aldıysa üstüne, aşağıda likidite aldıysa altına) başka bir mum daha gelmemelidir. Fiyat o mumun ötesine devam ediyorsa sweep geçersizdir.

Referans noktası (fitil uçları): Kırmızı daireyle işaretlenen tüm geçerli swing tepe/dipleri mumların en uç noktalarındadır (fitil dahil). Grafikte tepe ve dip noktası olarak yalnızca bu geçerli swing bölgeleri işaretlenmelidir.
4 mum kuralının sayım şekli: Çizimde dip/tepeyi oluşturan mum 1. mum olarak sayılıyor; o seviyenin altına/üstüne sarkmadan gelen mumlarla birlikte toplam 4 mum (1, 2, 3, 4) tamamlandığında swing geçerli oluyor.
İç yapı & Sweep ilişkisi (hatalı ekran görüntüsündeki 2 neden):
Soldaki tepeyi aşmayan (mavi çizginin altında kalan) veya ana aralık içinde kalan hiçbir nokta SH/SL değildir.
Bir SWP iki nedenden geçersiz olur: (a) geçersiz bir iç yapı SH/SL'si üzerinde oluşmuşsa, (b) likidite alan mumun ötesine sonraki mumlarda fiyat devam etmişse.
