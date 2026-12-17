import { useEffect, useRef } from "react";
import { PartImage } from "./PartImage";

export interface ZoomImage {
  src: string;
  label: string;
}

interface ImageZoomDialogProps {
  image: ZoomImage | null;
  closeLabel: string;
  onClose: () => void;
}

/** Enlarged view of one photo. A click anywhere or Esc closes it. */
export function ImageZoomDialog({ image, closeLabel, onClose }: ImageZoomDialogProps) {
  const ref = useRef<HTMLDialogElement | null>(null);

  useEffect(() => {
    if (image && ref.current && !ref.current.open) {
      ref.current.showModal();
    }
  }, [image]);

  if (!image) return null;

  return (
    <dialog
      ref={ref}
      className="zoom-dialog"
      aria-label={image.label}
      onClose={onClose}
      onClick={() => ref.current?.close()}
    >
      <PartImage src={image.src} alt={image.label} className="zoom-img" />
      <div className="zoom-bar">
        <span>{image.label}</span>
        <button type="button" className="btn-secondary" autoFocus>
          {closeLabel}
        </button>
      </div>
    </dialog>
  );
}
