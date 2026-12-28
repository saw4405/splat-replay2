/** 元の絵を描いた canvas を、インクが飛ぶように少しずつ消して、下の絵を現す。 */

const DURATION_MS = 1600;
const DELAY_MS = 400;
const SPLATS = 26;

export function inkReveal(canvas: HTMLCanvasElement, src: string): { destroy: () => void } {
  let frame = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let cancelled = false;
  const image = new Image();
  image.onload = () => {
    const context = cancelled ? null : canvas.getContext('2d');
    if (!context) return;
    const { width, height } = canvas;
    context.drawImage(image, 0, 0, width, height);
    timer = setTimeout(() => {
      const start = performance.now();
      let painted = 0;
      const paint = (now: number): void => {
        if (cancelled) return;
        const progress = Math.min(1, (now - start) / DURATION_MS);
        context.globalCompositeOperation = 'destination-out';
        for (; painted < Math.ceil(progress * SPLATS); painted += 1) {
          splat(context, width, height, painted);
        }
        if (progress < 1) frame = requestAnimationFrame(paint);
        else context.clearRect(0, 0, width, height);
      };
      frame = requestAnimationFrame(paint);
    }, DELAY_MS);
  };
  image.src = src;
  return {
    destroy: () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
      cancelAnimationFrame(frame);
    },
  };
}

/** 左から右へ進みながら、大きな玉と周りのしずくを置く。 */
function splat(context: CanvasRenderingContext2D, w: number, h: number, i: number): void {
  const noise = (n: number): number => Math.abs(Math.sin((i + 1) * 12.9898 + n * 78.233)) % 1;
  const x = (w * (i + noise(1))) / SPLATS;
  const y = h * (0.15 + 0.7 * ((i * 0.618) % 1));
  const radius = h * (0.24 + 0.18 * noise(2));
  context.beginPath();
  context.arc(x, y, radius, 0, Math.PI * 2);
  context.fill();
  for (let drop = 0; drop < 9; drop += 1) {
    const angle = (Math.PI * 2 * (drop + noise(drop + 3))) / 9;
    const reach = radius * (1.05 + 0.6 * noise(drop + 13));
    context.beginPath();
    context.arc(
      x + Math.cos(angle) * reach,
      y + Math.sin(angle) * reach,
      radius * (0.1 + 0.18 * noise(drop + 23)),
      0,
      Math.PI * 2
    );
    context.fill();
  }
}
