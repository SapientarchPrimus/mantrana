import { Check, ChevronDown, RefreshCw } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { call, type ModelList, NAMES, nice, type Seat, SEATS, type Setup, type State } from "./api";
import { Mark } from "./Mark";
import { Popover } from "./Popover";

type Props = {
  setup: Setup; state: State;
  onSeats: (seats: Seat[]) => void;
  onModel: (seat: Seat, model: string) => void;
  onDefault: (seat: Seat, model: string) => void;
  onAddKey: () => void;
};

export function Members({ setup, state, onSeats, onModel, onDefault, onAddKey }: Props) {
  return (
    <div className="members" role="group" aria-label="Who answers">
      {SEATS.map((seat) => {
        const on = setup.seats.includes(seat);
        const shut = setup.localOnly && seat !== "local";
        const needsKey = seat === "gemini" && !state.has_gemini_key;
        const alone = on && setup.seats.length === 1;
        const hint = shut ? `${NAMES[seat]} is blocked in a Local only chat`
          : needsKey && !on ? "Add a Gemini key to use this"
          : alone ? "At least one has to answer" : on ? `Leave ${NAMES[seat]} out` : `Include ${NAMES[seat]}`;
        return (
          <div className="member" key={seat} data-seat={seat} data-on={on || undefined} data-shut={shut || undefined}>
            <button type="button" className="switch" aria-pressed={on} disabled={shut} title={hint} aria-label={`${NAMES[seat]}: ${on ? "answering" : "not answering"}`}
              onClick={() => {
                if (needsKey && !on) onAddKey();
                else if (!alone) onSeats(SEATS.filter((s) => (s === seat ? !on : setup.seats.includes(s))));
              }}>
              <Mark seat={seat} size={17} hollow={!on} />{NAMES[seat]}
            </button>
            <Popover label={`Change ${NAMES[seat]}'s model`} disabled={shut}
              trigger={<><span>{needsKey ? "Needs a key" : nice(setup.models[seat])}</span><ChevronDown size={14} /></>}>
              {(close) => (
                <Models seat={seat} state={state} current={setup.models[seat]} isDefault={state.defaults[seat] === setup.models[seat]}
                  onDefault={() => { onDefault(seat, setup.models[seat]); close(); }} onPick={(m) => { onModel(seat, m); close(); }} />
              )}
            </Popover>
          </div>
        );
      })}
    </div>
  );
}

export function Gather({ setup, hasKey, onSeats, onAddKey }: { setup: Setup; hasKey: boolean; onSeats: (seats: Seat[]) => void; onAddKey: () => void }) {
  return (
    <div className="gather-in">
      {SEATS.map((seat) => {
        const on = setup.seats.includes(seat);
        const shut = setup.localOnly && seat !== "local";
        return (
          <button type="button" key={seat} aria-hidden="true" tabIndex={-1} data-on={on || undefined} disabled={shut} title={shut ? undefined : on ? `${NAMES[seat]} will answer` : `Bring in ${NAMES[seat]}`}
            onClick={() => {
              if (seat === "gemini" && !hasKey && !on) onAddKey();
              else if (!on || setup.seats.length > 1) onSeats(SEATS.filter((s) => (s === seat ? !on : setup.seats.includes(s))));
            }}>
            <Mark seat={seat} size={46} hollow={!on} />{NAMES[seat]}
          </button>
        );
      })}
    </div>
  );
}

function Models({ seat, state, current, isDefault, onPick, onDefault }: {
  seat: Seat; state: State; current: string; isDefault: boolean; onPick: (m: string) => void; onDefault: () => void;
}) {
  const [list, setList] = useState<ModelList | null>(null);
  const [typed, setTyped] = useState("");
  const here = useRef(true);
  const load = (refresh: boolean) => {
    setList(null);
    call<ModelList>("GET", `/models/${seat}${refresh ? "?refresh=true" : ""}`)
      .catch((e: Error): ModelList => ({ models: [], error: e.message })).then((l) => { if (here.current) setList(l); });
  };
  useEffect(() => { here.current = true; load(false); return () => { here.current = false; }; }, [seat]);
  const calls = state.status.gemini_today[current] ?? 0;
  const about = {
    claude: { normal: "Uses your Claude plan", near: "Close to your plan limit", reached: "Plan limit reached" }[state.status.claude_limit],
    gemini: `${calls} ${calls === 1 ? "call" : "calls"} to this model today`,
    local: "Runs on this laptop",
  }[seat];
  return (
    <div className="menu">
      <div className="menu-top">
        <span><b>{NAMES[seat]}</b><small>{about}</small></span>
        <button type="button" className="icon" disabled={!list} aria-label="Refresh list" title="Refresh list" onClick={() => load(true)}><RefreshCw size={16} /></button>
      </div>
      <div className="models">
        {!list && <p>Getting the list</p>}
        {list?.error && <p className="problem">{list.error}</p>}
        {list && !list.error && list.models.length === 0 && <p>No models found.</p>}
        {list?.models.map((m) => (
          <button type="button" className="row" key={m.name} aria-pressed={m.name === current} title={m.name} onClick={() => onPick(m.name)}>
            <span>{nice(m.name)}{m.note && <small>{m.note}</small>}</span>
            {m.name === current && <Check size={17} />}
          </button>
        ))}
      </div>
      <div className="menu-foot">
        <div className="typed">
          <input value={typed} maxLength={120} onChange={(e) => setTyped(e.target.value.replace(/\s/g, ""))} placeholder="Type another model's name" aria-label="Another model's name"
            onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); if (typed) onPick(typed); } }} />
          {typed && <button type="button" className="main" onClick={() => onPick(typed)}>Use</button>}
        </div>
        {!isDefault && <button type="button" className="row" onClick={onDefault}>Start new chats with {nice(current)}</button>}
      </div>
    </div>
  );
}
