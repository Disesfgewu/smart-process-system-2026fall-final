// Same rule as the backend preprocessing: foreground is brightness above 25, with a 5% margin.
const THRESHOLD = 25;
const MARGIN = 0.05;
const cache = new Map<string, Promise<string>>();

function crop(img: HTMLImageElement): string | null {
  const { naturalWidth: width, naturalHeight: height } = img;
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  ctx.drawImage(img, 0, 0);
  const { data } = ctx.getImageData(0, 0, width, height);
  let left = width;
  let top = height;
  let right = -1;
  let bottom = -1;
  for (let i = 0; i < data.length; i += 4) {
    if (Math.max(data[i], data[i + 1], data[i + 2]) <= THRESHOLD) continue;
    const x = (i / 4) % width;
    const y = Math.floor(i / 4 / width);
    left = Math.min(left, x);
    right = Math.max(right, x);
    top = Math.min(top, y);
    bottom = Math.max(bottom, y);
  }
  if (right < 0) return null;
  const long = Math.max(right - left, bottom - top) + 1;
  const side = Math.ceil(long * (1 + 2 * MARGIN));
  const out = document.createElement("canvas");
  out.width = side;
  out.height = side;
  const target = out.getContext("2d");
  if (!target) return null;
  target.fillStyle = "black";
  target.fillRect(0, 0, side, side);
  target.drawImage(canvas, (side - right - left - 1) / 2, (side - bottom - top - 1) / 2);
  return out.toDataURL("image/png");
}

/** Resolves to a cropped data URL, or to the original URL when cropping is not possible. */
export function trimDarkMargins(src: string): Promise<string> {
  let result = cache.get(src);
  if (!result) {
    result = new Promise<string>((resolve) => {
      const img = new Image();
      img.onload = () => resolve(crop(img) ?? src);
      img.onerror = () => resolve(src);
      img.src = src;
    });
    cache.set(src, result);
  }
  return result;
}
