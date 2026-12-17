import { ImgHTMLAttributes, useEffect, useState } from "react";
import { trimDarkMargins } from "./trimDarkMargins";

type PartImageProps = ImgHTMLAttributes<HTMLImageElement> & { src: string };

/** Sample photos are mostly black background, so show them cropped to the part. */
export function PartImage({ src, ...rest }: PartImageProps) {
  const [trimmed, setTrimmed] = useState<{ from: string; url: string } | null>(null);

  useEffect(() => {
    let alive = true;
    void trimDarkMargins(src).then((url) => {
      if (alive) setTrimmed({ from: src, url });
    });
    return () => {
      alive = false;
    };
  }, [src]);

  return <img {...rest} src={trimmed?.from === src ? trimmed.url : src} />;
}
