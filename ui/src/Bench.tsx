import { useEffect, useRef, useState } from "react";
import { call, type Chat, type ModelList, modelOf, NAMES, type Seat, SEATS, type State } from "./api";

type Props = {
  chat: Chat; state: State;
  onSeat: (seat: Seat) => void;
  onModel: (seat: Seat, model: string) => void;
  onDefault: (seat: Seat, model: string) => void;
  onAddKey: () => void;
};

function ModelMenu({ seat, current, isDefault, onPick, onDefault, onClose }: {
  seat: Seat; current: string; isDefault: boolean;
  onPick: (model: string) => void; onDefault: () => void; onClose: () => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [list, setList] = useState<ModelList | null>(null);
  const [typed, setTyped] = useState("");

  const load = (refresh: boolean) => {
    setList(null);
    call<ModelList>("GET", `/models/${seat}${refresh ? "?refresh=true" : ""}`)
      .then(setList)
      .catch((e: Error) => setList({ models: [], error: e.message }));
  };
  useEffect(() => {
    load(false);
    const away = (e: Event) => { if (!box.current?.parentElement?.contains(e.target as Node)) onClose(); };
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", key); };
  }, [seat]);

  return (
    <div className="menu" ref={box} role="group" aria-label={`Models for ${NAMES[seat]}`}>
      <div className="menu-list">
        {!list && <p>Getting the list from {seat === "local" ? "Ollama" : NAMES[seat]}</p>}
        {list?.error && <p className="problem">{list.error}</p>}
        {list?.models.map((m) => (
          <button type="button" key={m.name} aria-pressed={m.name === current} onClick={() => { onPick(m.name); onClose(); }}>
            <span>{m.name}</span>{m.note && <small>{m.note}</small>}
          </button>
        ))}
      </div>
      <form onSubmit={(e) => { e.preventDefault(); if (typed.trim()) { onPick(typed.trim()); onClose(); } }}>
        <input value={typed} onChange={(e) => setTyped(e.target.value.replace(/\s/g, ""))} placeholder="Other model name" aria-label="Other model name" />
        <button type="submit" disabled={!typed}>Use</button>
      </form>
      <div className="menu-foot">
        <button type="button" onClick={() => load(true)}>Refresh list</button>
        <button type="button" disabled={isDefault} onClick={onDefault}>
          {isDefault ? "Default for new chats" : `Make ${current} the default`}
        </button>
      </div>
    </div>
  );
}

export function Bench({ chat, state, onSeat, onModel, onDefault, onAddKey }: Props) {
  const [open, setOpen] = useState<Seat | null>(null);
  const seats = chat.local_only ? SEATS.slice(0, 1) : SEATS;
  const notes: Record<Seat, string | null> = {
    local: "On this laptop",
    claude: { normal: "Uses your plan", near: "Close to your plan limit", reached: "Plan limit reached" }[state.status.claude_limit],
    gemini: `${state.status.gemini_today[chat.gemini_model] ?? 0} calls today`,
  };
  return (
    <div className="bench" role="radiogroup" aria-label="Who answers">
      {seats.map((seat) => {
        const needsKey = seat === "gemini" && !state.has_gemini_key;
        const model = modelOf(chat, seat);
        return (
          <div className="seat" key={seat} data-seat={seat} data-on={chat.seat === seat || undefined}>
            <label>
              <input type="radio" name="seat" checked={chat.seat === seat} onChange={() => (needsKey ? onAddKey() : onSeat(seat))} />
              <strong>{NAMES[seat]}</strong>
              <span className={seat === "claude" && state.status.claude_limit !== "normal" ? "loud" : ""}>
                {needsKey ? "Needs a key" : notes[seat]}
              </span>
            </label>
            <button type="button" className="model" aria-expanded={open === seat} title={`Change ${NAMES[seat]}'s model`}
              onClick={() => setOpen(open === seat ? null : seat)}>
              <span>{model}</span>
              <svg viewBox="0 0 10 6" aria-hidden="true"><path d="M1 1l4 4 4-4" /></svg>
            </button>
            {open === seat && (
              <ModelMenu seat={seat} current={model} isDefault={state.defaults[seat] === model}
                onPick={(m) => onModel(seat, m)} onDefault={() => onDefault(seat, model)} onClose={() => setOpen(null)} />
            )}
          </div>
        );
      })}
    </div>
  );
}
