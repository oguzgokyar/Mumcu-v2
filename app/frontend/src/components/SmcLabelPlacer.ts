/**
 * Grafik etiketleri için öncelik tabanlı çakışma önleyici (Label Collision Avoidance).
 *
 * Tüm kutu/çizgi çizimleri bittikten sonra çağrılır:
 * 1. Yüksek öncelikli etiketler (R:R TP/SL/Giriş -> Primary -> Context) önce yerleşir.
 * 2. Çakışma varsa dikeyde küçük adımlarla boş alana kaydırılır.
 * 3. Boş yer kalmazsa düşük öncelikli (optional) etiketler gizlenir — yazı yığılması oluşmaz.
 */

export type ChartDensityMode = 'focus' | 'balanced' | 'all';

export interface LabelItem {
  priority: number;
  text: string;
  x: number;
  y: number;
  fg: string;
  bg?: string;
  border?: string;
  align?: 'left' | 'right' | 'center';
  kind?: 'pill' | 'text';
  optional?: boolean;
}

interface Rect {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

const PAD_X = 5;
const PILL_H = 16;
const TEXT_H = 12;
const MARGIN = 2;

function overlaps(a: Rect, b: Rect): boolean {
  return !(
    a.x2 + MARGIN <= b.x1 ||
    a.x1 >= b.x2 + MARGIN ||
    a.y2 + MARGIN <= b.y1 ||
    a.y1 >= b.y2 + MARGIN
  );
}

export class LabelPlacer {
  private items: LabelItem[] = [];

  add(item: LabelItem): void {
    if (!item.text) return;
    if (!Number.isFinite(item.x) || !Number.isFinite(item.y)) return;
    this.items.push(item);
  }

  flush(ctx: CanvasRenderingContext2D, width: number, height: number): void {
    if (this.items.length === 0) return;

    // Yüksek öncelikli etiketleri öne al (eşit öncelikte son eklenen / daha güncel öne geçer)
    const ordered = this.items
      .map((item, idx) => ({ item, idx }))
      .sort((a, b) => b.item.priority - a.item.priority || b.idx - a.idx);

    const placed: Rect[] = [];
    const offsets = [0, -18, 18, -36, 36, -54, 54];
    const hardOffsets = [0, -18, 18, -36, 36, -54, 54, -72, 72];

    ctx.save();
    for (const { item } of ordered) {
      const isPill = item.kind !== 'text';
      ctx.font = isPill
        ? '600 10px "JetBrains Mono", ui-monospace, monospace'
        : '600 9px "JetBrains Mono", ui-monospace, monospace';

      const textW = ctx.measureText(item.text).width;
      const boxW = isPill ? textW + PAD_X * 2 : textW + 4;
      const boxH = isPill ? PILL_H : TEXT_H;

      const align = item.align ?? 'left';
      let drawX = item.x;
      if (align === 'right') drawX = item.x - boxW;
      else if (align === 'center') drawX = item.x - boxW / 2;

      // Sağ / sol kenardan taşmayı engelle
      drawX = Math.max(4, Math.min(width - boxW - 4, drawX));

      const tryList = item.optional ? offsets.slice(0, 3) : hardOffsets;
      let chosenY: number | null = null;
      let chosenRect: Rect | null = null;

      for (const dy of tryList) {
        const candY = item.y + dy;
        const y1 = candY - boxH / 2;
        const y2 = candY + boxH / 2;
        if (y1 < 4 || y2 > height - 4) continue;

        const rect: Rect = { x1: drawX, y1, x2: drawX + boxW, y2 };
        let hit = false;
        for (const p of placed) {
          if (overlaps(rect, p)) {
            hit = true;
            break;
          }
        }
        if (!hit) {
          chosenY = candY;
          chosenRect = rect;
          break;
        }
      }

      if (chosenY === null || chosenRect === null) {
        // Optional (context) veya aşırı sıkışmış düşük öncelikli etiketleri atla
        if (item.optional || item.priority < 75) continue;
        // Kritik R:R / Giriş-Çıkış rozeti için ekrana sığdırarak çiz
        chosenY = Math.max(boxH / 2 + 4, Math.min(height - boxH / 2 - 4, item.y));
        chosenRect = {
          x1: drawX,
          y1: chosenY - boxH / 2,
          x2: drawX + boxW,
          y2: chosenY + boxH / 2,
        };
      }

      placed.push(chosenRect);

      if (isPill) {
        ctx.fillStyle = item.bg ?? 'rgba(15, 23, 42, 0.92)';
        ctx.beginPath();
        ctx.roundRect(drawX, chosenRect.y1, boxW, boxH, 4);
        ctx.fill();
        if (item.border) {
          ctx.strokeStyle = item.border;
          ctx.lineWidth = 1;
          ctx.stroke();
        }
        ctx.fillStyle = item.fg;
        ctx.textBaseline = 'middle';
        ctx.textAlign = 'left';
        ctx.fillText(item.text, drawX + PAD_X, chosenY + 0.5);
      } else {
        ctx.fillStyle = item.fg;
        ctx.textBaseline = 'middle';
        ctx.textAlign = 'left';
        ctx.fillText(item.text, drawX + 2, chosenY + 0.5);
      }
    }
    ctx.restore();
  }
}
