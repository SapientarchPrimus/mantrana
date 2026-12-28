import { Lock, MoreHorizontal, PanelLeftClose, Search, Settings, SquarePen } from "lucide-react";
import { useMemo, useState } from "react";
import type { Chat } from "./api";
import { Popover } from "./Popover";

function when(stamp: string): string {
  const day = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((day(new Date()) - day(new Date(stamp))) / 86_400_000);
  return days <= 0 ? "Today" : days === 1 ? "Yesterday" : days < 7 ? "This week" : days < 31 ? "This month" : "Older";
}

export function Sidebar({ chats, current, onOpen, onNew, onRename, onDelete, onSettings, onHide }: {
  chats: Chat[]; current?: number;
  onOpen: (id: number) => void; onNew: () => void; onRename: (c: Chat) => void; onDelete: (c: Chat) => void;
  onSettings: () => void; onHide: () => void;
}) {
  const [find, setFind] = useState("");
  const groups = useMemo(() => {
    const out: [string, Chat[]][] = [];
    for (const c of chats.filter((c) => c.title.toLowerCase().includes(find.trim().toLowerCase()))) {
      const label = when(c.updated);
      if (out.at(-1)?.[0] !== label) out.push([label, []]);
      out.at(-1)![1].push(c);
    }
    return out;
  }, [chats, find]);
  return (
    <nav aria-label="Chats">
      <div className="nav-top">
        <strong>Mantrana</strong>
        <button type="button" className="icon" aria-label="Hide sidebar" title="Hide sidebar" onClick={onHide}><PanelLeftClose size={19} /></button>
      </div>
      <button type="button" className="nav-row" onClick={onNew}><SquarePen size={18} />New chat</button>
      <label className="nav-row find">
        <Search size={18} />
        <input value={find} onChange={(e) => setFind(e.target.value)} placeholder="Search chats" aria-label="Search chats" />
      </label>
      <div className="chats">
        {groups.map(([label, items]) => (
          <section key={label}>
            <h2>{label}</h2>
            {items.map((c) => (
              <div className="chat" key={c.id} data-on={c.id === current || undefined}>
                <button type="button" title={c.title} aria-current={c.id === current || undefined} onClick={() => onOpen(c.id)}>
                  {!!c.local_only && <Lock size={14} aria-label="Local only" />}<span>{c.title}</span>
                </button>
                <Popover label={`Options for ${c.title}`} trigger={<MoreHorizontal size={17} />}>
                  {(close) => (
                    <div className="menu small">
                      <button type="button" className="row" onClick={() => { onRename(c); close(); }}>Rename</button>
                      <button type="button" className="row problem" onClick={() => { onDelete(c); close(); }}>Delete</button>
                    </div>
                  )}
                </Popover>
              </div>
            ))}
          </section>
        ))}
        {groups.length === 0 && <p>{find ? "No chats match that." : "Your chats will be listed here."}</p>}
      </div>
      <button type="button" className="nav-row" onClick={onSettings}><Settings size={18} />Settings</button>
    </nav>
  );
}
