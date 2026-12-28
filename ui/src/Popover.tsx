import { type ReactNode, useEffect, useLayoutEffect, useRef, useState } from "react";

const GAP = 6;
const EDGE = 8;

export function Popover({ label, trigger, className, disabled, children }: {
  label: string; disabled?: boolean; trigger: ReactNode; className?: string; children: (close: () => void) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const sheet = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const el = sheet.current;
    if (!open || !el || !button.current) return;
    el.showPopover();
    const at = button.current.getBoundingClientRect();
    const below = innerHeight - at.bottom, above = at.top;
    const under = below >= 380 || below >= above;
    el.style.maxHeight = `${(under ? below : above) - GAP - EDGE}px`;
    el.style.top = under ? `${at.bottom + GAP}px` : "auto";
    el.style.bottom = under ? "auto" : `${innerHeight - at.top + GAP}px`;
    const across = () => {
      const width = el.offsetWidth;
      const left = at.left + width + EDGE > innerWidth ? at.right - width : at.left;
      el.style.left = `${Math.max(EDGE, Math.min(left, innerWidth - width - EDGE))}px`;
    };
    across();
    const sized = new ResizeObserver(across);
    sized.observe(el);
    return () => sized.disconnect();
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const outside = (e: Event) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") { e.preventDefault(); setOpen(false); button.current?.focus(); } };
    const shut = () => setOpen(false);
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    document.addEventListener("scroll", outside, true);
    document.addEventListener("keydown", key);
    addEventListener("resize", shut);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
      document.removeEventListener("scroll", outside, true);
      document.removeEventListener("keydown", key);
      removeEventListener("resize", shut);
    };
  }, [open]);

  return (
    <div className={`pop ${className ?? ""}`} ref={box} data-open={open || undefined}>
      <button type="button" ref={button} aria-label={label} title={label} disabled={disabled} aria-expanded={open} onClick={() => setOpen(!open)}>{trigger}</button>
      {open && <div className="sheet" popover="manual" ref={sheet}>{children(() => setOpen(false))}</div>}
    </div>
  );
}
