import { FileText, Paperclip, X } from "lucide-react";
import { useRef, useState } from "react";
import type { Attached } from "./api";
import { Dialog } from "./Dialog";

export type Pending = { key: number; name: string; id?: number; url?: string; note?: string; error?: string };

export const ACCEPT = "image/png,image/jpeg,image/webp,image/gif,image/bmp,.pdf,.docx,.pptx,.xlsx,.txt,.md,.csv,.json,.py,.js,.ts,.tsx,.java,.c,.cpp,.h,.cs,.go,.rs,.html,.css,.sql,.xml,.yaml,.yml,.toml,.ini,.log,.tex,.ipynb,.sh,.ino";

export function AttachButton({ onFiles, disabled }: { onFiles: (files: File[]) => void; disabled: boolean }) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <>
      <button type="button" className="icon attach" aria-label="Attach files" title="Attach photos or files. You can also paste or drop them here." disabled={disabled} onClick={() => input.current?.click()}>
        <Paperclip size={18} />
      </button>
      <input ref={input} type="file" multiple hidden accept={ACCEPT} onChange={(e) => { onFiles([...(e.target.files ?? [])]); e.target.value = ""; }} />
    </>
  );
}

export function PendingFiles({ files, onRemove }: { files: Pending[]; onRemove: (key: number) => void }) {
  if (!files.length) return null;
  return (
    <ul className="chips" aria-label="Attachments">
      {files.map((f) => (
        <li key={f.key} data-bad={f.error ? true : undefined} data-busy={!f.id && !f.error ? true : undefined}>
          {f.url ? <img src={f.url} alt="" /> : <FileText size={20} />}
          <span><b title={f.name}>{f.name}</b><small role={f.error ? "alert" : "status"}>{f.error ?? (f.id ? f.note || "Ready" : "Reading")}</small></span>
          <button type="button" className="icon" aria-label={`Remove ${f.name}`} title="Remove" onClick={() => onRemove(f.key)}><X size={15} /></button>
        </li>
      ))}
    </ul>
  );
}

export function SentFiles({ files }: { files: Attached[] }) {
  const [open, setOpen] = useState<Attached | null>(null);
  if (!files.length) return null;
  return (
    <div className="sent">
      {files.map((f) => f.kind === "picture" ? (
        <button type="button" key={f.id} title={f.name} aria-label={`Open ${f.name}`} onClick={() => setOpen(f)}><img src={`/api/files/${f.id}/picture`} alt={f.name} /></button>
      ) : <span key={f.id} title={f.note || f.name}><FileText size={16} />{f.name}</span>)}
      {open && (
        <Dialog title={open.name} onClose={() => setOpen(null)}>
          <img className="large" src={`/api/files/${open.id}/picture`} alt={open.name} />
          {open.note && <p>{open.note}</p>}
          <div className="actions"><button type="button" autoFocus onClick={() => setOpen(null)}>Close</button></div>
        </Dialog>
      )}
    </div>
  );
}
