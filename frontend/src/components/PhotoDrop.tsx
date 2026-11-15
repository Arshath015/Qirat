import { useEffect, useRef, useState, DragEvent } from "react";

export const ACCEPTED = ["image/jpeg", "image/png", "image/webp"];
export const MAX_BYTES = 8 * 1024 * 1024;

/** Returns an error message, or "" when the file is acceptable. Mirrors the server's checks. */
export function validatePhoto(f: File): string {
  if (!ACCEPTED.includes(f.type)) return "Photos must be JPEG, PNG or WebP.";
  if (f.size > MAX_BYTES) return "That photo is larger than 8 MB.";
  return "";
}

type Props = { file: File | null; onChange: (f: File | null) => void; onError: (msg: string) => void };

/** Drag-and-drop, click-to-choose, and keyboard-accessible photo picker with a preview. */
export default function PhotoDrop({ file, onChange, onError }: Props) {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const [preview, setPreview] = useState("");

  useEffect(() => {
    if (!file) { setPreview(""); return; }
    const url = URL.createObjectURL(file);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  function take(files: FileList | null | undefined) {
    const f = files?.[0];
    if (!f) return;
    const problem = validatePhoto(f);
    if (problem) { onError(problem); return; }
    onError("");
    onChange(f);
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setOver(false);
    take(e.dataTransfer?.files);
  }

  if (file) {
    return (
      <div className="photo-chosen">
        {preview && <img src={preview} alt="Chosen photo preview" />}
        <span>{file.name} <span className="muted">({Math.max(1, Math.round(file.size / 1024))} KB)</span></span>
        <button type="button" onClick={() => { onChange(null); onError(""); if (input.current) input.current.value = ""; }}>Remove</button>
      </div>
    );
  }

  return (
    <div
      className={`dropzone${over ? " over" : ""}`}
      onDragOver={(e) => { e.preventDefault(); setOver(true); }}
      onDragEnter={(e) => { e.preventDefault(); setOver(true); }}
      onDragLeave={() => setOver(false)}
      onDrop={onDrop}
      data-testid="dropzone"
    >
      <input
        ref={input}
        id="photo-input"
        type="file"
        accept={ACCEPTED.join(",")}
        aria-label="Reference photo"
        className="visually-hidden"
        onChange={(e) => { take(e.target.files); e.target.value = ""; }}
      />
      <label htmlFor="photo-input" className="dropzone-label">
        <strong>Drop a photo here</strong> or <span className="link-like">choose a file</span>
        <span className="muted"> · JPEG, PNG or WebP, up to 8 MB. You can also paste an image into the message box.</span>
      </label>
    </div>
  );
}
