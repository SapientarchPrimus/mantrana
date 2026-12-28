import { Check, ChevronDown, ChevronLeft, ChevronRight, RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import { call, type ModelList, NAMES, nice, type Seat, SEATS, type Setup, type State, type Who } from "./api";
import { Popover } from "./Popover";

type Props = {
  setup: Setup; state: State;
  onWho: (who: Who) => void;
  onModel: (seat: Seat, model: string) => void;
  onDefault: (seat: Seat, model: string) => void;
  onAddKey: () => void;
};

export function Picker(props: Props) {
  const { setup } = props;
  const label = setup.seat === "all" ? "All three" : nice(setup.models[setup.seat]);
  return (
    <Popover label="Choose who answers" className="picker" trigger={<><span>{label}</span><ChevronDown size={16} /></>}>
      {(close) => <Menu {...props} close={close} />}
    </Popover>
  );
}

function Menu({ setup, state, onWho, onModel, onDefault, onAddKey, close }: Props & { close: () => void }) {
  const [inside, setInside] = useState<Seat | null>(null);
  if (inside) {
    return <Models seat={inside} current={setup.models[inside]} isDefault={state.defaults[inside] === setup.models[inside]}
      onBack={() => setInside(null)} onDefault={() => onDefault(inside, setup.models[inside])}
      onPick={(model) => { onModel(inside, model); setInside(null); }} />;
  }
  const calls = state.status.gemini_today[setup.models.gemini] ?? 0;
  const about: Record<Seat, string> = {
    claude: { normal: "Uses your Claude plan", near: "Close to your plan limit", reached: "Plan limit reached" }[state.status.claude_limit],
    gemini: state.has_gemini_key ? `${calls} ${calls === 1 ? "call" : "calls"} today` : "Needs a key",
    local: "Runs on this laptop",
  };
  const pick = (who: Who) => { onWho(who); close(); };
  return (
    <div className="menu">
      {!setup.localOnly && (
        <button type="button" className="row" aria-pressed={setup.seat === "all"} onClick={() => pick("all")}>
          <span><b>All three</b><small>Watch their answers side by side</small></span>
          {setup.seat === "all" && <Check size={18} />}
        </button>
      )}
      {SEATS.filter((s) => !setup.localOnly || s === "local").map((seat) => (
        <div className="split" key={seat}>
          <button type="button" className="row" aria-pressed={setup.seat === seat}
            onClick={() => { if (seat === "gemini" && !state.has_gemini_key) { onAddKey(); close(); } else pick(seat); }}>
            <span><b>{NAMES[seat]}</b><small>{about[seat]}</small></span>
            {setup.seat === seat && <Check size={18} />}
          </button>
          <button type="button" className="change" aria-label={`Change ${NAMES[seat]}'s model`} onClick={() => setInside(seat)}>
            <span>{nice(setup.models[seat]).replace(/^Gemini /, "")}</span><ChevronRight size={16} />
          </button>
        </div>
      ))}
    </div>
  );
}

function Models({ seat, current, isDefault, onBack, onPick, onDefault }: {
  seat: Seat; current: string; isDefault: boolean; onBack: () => void; onPick: (m: string) => void; onDefault: () => void;
}) {
  const [list, setList] = useState<ModelList | null>(null);
  const [typed, setTyped] = useState("");
  const load = (refresh: boolean) => {
    setList(null);
    call<ModelList>("GET", `/models/${seat}${refresh ? "?refresh=true" : ""}`)
      .then(setList).catch((e: Error) => setList({ models: [], error: e.message }));
  };
  useEffect(() => load(false), [seat]);
  return (
    <div className="menu">
      <div className="menu-top">
        <button type="button" className="icon" aria-label="Back" title="Back" onClick={onBack} autoFocus><ChevronLeft size={18} /></button>
        <b>{NAMES[seat]} models</b>
        <button type="button" className="icon" aria-label="Refresh list" title="Refresh list" onClick={() => load(true)}><RefreshCw size={16} /></button>
      </div>
      <div className="models">
        {!list && <p>Getting the list</p>}
        {list?.error && <p className="problem">{list.error}</p>}
        {list?.models.map((m) => (
          <button type="button" className="row" key={m.name} aria-pressed={m.name === current} title={m.name} onClick={() => onPick(m.name)}>
            <span>{nice(m.name)}{m.note && <small>{m.note}</small>}</span>
            {m.name === current && <Check size={18} />}
          </button>
        ))}
      </div>
      <form onSubmit={(e) => { e.preventDefault(); if (typed) onPick(typed); }}>
        <input value={typed} onChange={(e) => setTyped(e.target.value.replace(/\s/g, ""))} placeholder="Type another model's name" aria-label="Another model's name" />
      </form>
      {!isDefault && <button type="button" className="row" onClick={onDefault}>Use {nice(current)} for new chats</button>}
    </div>
  );
}
