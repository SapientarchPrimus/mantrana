import { Check, Lock, Monitor, Moon, MoreHorizontal, PanelLeft, Plus, Search, Settings, Sun, X } from "lucide-react";
import { useMemo, useState } from "react";
import type { Chat, Theme } from "./api";
import { Marks } from "./Mark";
import { Popover } from "./Popover";

const THEMES: [Theme, string, typeof Sun][] = [["light", "Light", Sun], ["dark", "Dark", Moon], ["system", "Follow Windows", Monitor]];

export function Bar({ theme, chat, plain, chatsOpen, onNew, onChats, onTheme, onSettings, onRename, onDelete }: {
  theme: Theme; chat?: Chat; plain: boolean; chatsOpen: boolean; onNew: () => void; onChats: () => void; onTheme: (t: Theme) => void; onSettings: () => void;
  onRename: (c: Chat) => void; onDelete: (c: Chat) => void;
}) {
  const [, , Now] = THEMES.find(([t]) => t === theme) ?? THEMES[2];
  return (
    <header className="top">
      <nav aria-label="Main">
        <button type="button" aria-expanded={chatsOpen} onClick={onChats}><PanelLeft size={18} />Chats</button>
        <button type="button" onClick={onNew}><Plus size={18} />New chat</button>
      </nav>
      <div className="title">
        {!!chat?.local_only && <Lock size={14} aria-label="Local only" />}
        {chat && !plain && <span title={chat.title}>{chat.title}</span>}
      </div>
      <div className="top-end">
        {chat && <ChatMenu chat={chat} onRename={onRename} onDelete={onDelete} />}
        <Popover label="Theme" trigger={<Now size={18} />}>
          {(close) => (
            <div className="menu small">
              {THEMES.map(([value, label, Icon]) => (
                <button type="button" className="row" key={value} aria-pressed={theme === value} onClick={() => { onTheme(value); close(); }}>
                  <span className="with"><Icon size={16} />{label}</span>{theme === value && <Check size={16} />}
                </button>
              ))}
            </div>
          )}
        </Popover>
        <button type="button" className="icon" aria-label="Settings" title="Settings" onClick={onSettings}><Settings size={18} /></button>
      </div>
    </header>
  );
}

function when(stamp: string): string {
  const day = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((day(new Date()) - day(new Date(stamp))) / 86_400_000);
  return days <= 0 ? "Today" : days === 1 ? "Yesterday" : days < 7 ? "This week" : days < 31 ? "This month" : "Older";
}

export function ChatMenu({ chat, onRename, onDelete }: { chat: Chat; onRename: (c: Chat) => void; onDelete: (c: Chat) => void }) {
  return (
    <Popover label={`Options for ${chat.title.slice(0, 60)}`} className="options" trigger={<MoreHorizontal size={18} />}>
      {(close) => (
        <div className="menu small">
          <button type="button" className="row" onClick={() => { close(); onRename(chat); }}>Rename</button>
          <button type="button" className="row problem" onClick={() => { close(); onDelete(chat); }}>Delete</button>
        </div>
      )}
    </Popover>
  );
}

export function Chats({ chats, current, onOpen, onRename, onDelete, onClose }: {
  chats: Chat[]; current?: number; onOpen: (id: number) => void;
  onRename: (c: Chat) => void; onDelete: (c: Chat) => void; onClose: () => void;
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
    <aside className="drawer" aria-label="Chats">
      <div className="drawer-top">
        <h2>Chats</h2>
        <button type="button" className="icon" aria-label="Close chats" title="Close chats" onClick={onClose}><X size={18} /></button>
      </div>
      <label className="find"><Search size={16} />
        <input value={find} onChange={(e) => setFind(e.target.value)} placeholder="Search" aria-label="Search chats" />
      </label>
      <div className="list">
        {groups.map(([label, items]) => (
          <section key={label}>
            <h3>{label}</h3>
            {items.map((c) => (
              <div className="chat" key={c.id} data-on={c.id === current || undefined}>
                <button type="button" title={c.title} aria-current={c.id === current || undefined} onClick={() => onOpen(c.id)}>
                  {!!c.local_only && <Lock size={13} aria-label="Local only" />}<span>{c.title}</span><Marks seats={c.seats} size={10} />
                </button>
                <ChatMenu chat={c} onRename={onRename} onDelete={onDelete} />
              </div>
            ))}
          </section>
        ))}
        {groups.length === 0 && <p>{find ? "No chats match that." : "Questions you ask will be saved here."}</p>}
      </div>
    </aside>
  );
}
