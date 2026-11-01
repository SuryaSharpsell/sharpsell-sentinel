import { useRef, useState, type DragEvent } from "react";

export function FilePick({
  label,
  hint,
  accept,
  multiple = false,
  required = false,
  files,
  onChange,
}: {
  label: string;
  hint?: string;
  accept: string;
  multiple?: boolean;
  required?: boolean;
  files: File[];
  onChange: (files: File[]) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);

  const take = (list: FileList | null) => {
    if (!list) return;
    const picked = Array.from(list);
    onChange(multiple ? [...files, ...picked] : picked.slice(0, 1));
  };
  const drop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    take(e.dataTransfer.files);
  };

  return (
    <div>
      <span className="label">
        {label} {required ? <span className="text-red-500">*</span> : <span className="font-normal text-slate-400">(optional)</span>}
      </span>
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={drop}
        className={`flex items-center gap-3 rounded-lg border-2 border-dashed px-3 py-3 transition ${
          over ? "border-indigo-400 bg-indigo-50" : "border-slate-200 bg-slate-50/50"
        }`}
      >
        <button type="button" className="btn-secondary shrink-0" onClick={() => input.current?.click()}>
          <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.8">
            <path d="M10 13V3m0 0L6 7m4-4l4 4M3 13v2a2 2 0 002 2h10a2 2 0 002-2v-2" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          Upload
        </button>
        <div className="min-w-0 flex-1 text-sm">
          {files.length === 0 ? (
            <span className="text-slate-400">or drop {multiple ? "files" : "a file"} here</span>
          ) : (
            <ul className="space-y-0.5">
              {files.map((f, i) => (
                <li key={`${f.name}-${i}`} className="flex items-center gap-2">
                  <span className="truncate text-slate-800">{f.name}</span>
                  <span className="shrink-0 text-xs text-slate-400">{(f.size / 1024 / 1024).toFixed(1)} MB</span>
                  <button
                    type="button"
                    className="shrink-0 text-xs text-slate-400 hover:text-red-600"
                    onClick={() => onChange(files.filter((_, j) => j !== i))}
                  >
                    Remove
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
        <input
          ref={input}
          type="file"
          className="hidden"
          accept={accept}
          multiple={multiple}
          onChange={(e) => {
            take(e.target.files);
            e.target.value = "";
          }}
        />
      </div>
      {hint && <p className="hint">{hint}</p>}
    </div>
  );
}
