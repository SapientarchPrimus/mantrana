import { Check, ChevronDown } from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";
import { SentFiles } from "./Attach";
import { AnswerView, Unasked } from "./AnswerView";
import { type Answer, type Decider, NAMES, type Question, type Seat, SEATS, type Status } from "./api";
import { Mark, Together } from "./Mark";
import { Popover } from "./Popover";

type Props = {
  question: Question; last: boolean; busy: boolean; localOnly: boolean; decider: Decider;
  onConfer: () => void; onDecider: (who: Decider) => void;
  onAsk: (seat: Seat) => void; onStop: (answerId: number) => void; onFollow: (answerId: number) => void;
  onEnd: (answer: Answer | null, status?: Status) => void; onAddKey: () => void;
};

const size = (text: string) => (text.length > 220 || text.split("\n").length > 3 ? "long" : text.length > 80 ? "medium" : "short");

export function Round({ question, last, busy, localOnly, decider, onConfer, onDecider, onAsk, onStop, onFollow, onEnd, onAddKey }: Props) {
  const [reading, setReading] = useState<Seat | "team" | null>(null);
  const [whole, setWhole] = useState(false);
  const [cut, setCut] = useState(false);
  const asked = useRef<HTMLHeadingElement>(null);
  useLayoutEffect(() => {
    const el = asked.current!;
    const measure = () => { if (!whole) setCut(size(question.text) === "long" && el.scrollHeight > el.clientHeight + 6); };
    measure();
    const watch = new ResizeObserver(measure);
    watch.observe(el);
    return () => watch.disconnect();
  }, [whole]);

  const latest = SEATS.map((s) => question.answers.filter((a) => a.seat === s).at(-1)).filter((a) => a !== undefined);
  const verdict = question.verdict;
  const conferring = verdict?.status === "running" || question.notes.some((n) => n.status === "running");
  const settled = !conferring && latest.every((a) => a.status !== "running");
  const team = SEATS.filter((s) => latest.some((a) => a.seat === s && a.status === "done"));
  const lead = (reading === "team" ? verdict : latest.find((a) => a.seat === reading))
    ?? (conferring ? verdict : undefined)
    ?? (settled ? [...latest, ...(verdict ? [verdict] : [])].find((a) => a.id === question.carried) : undefined)
    ?? latest.find((a) => a.status === "done" || a.status === "running") ?? latest[0];
  const rest = [...(verdict ? [verdict] : []), ...latest].filter((a) => a !== lead);
  const missing = last && settled && !busy && !localOnly ? SEATS.filter((s) => !latest.some((a) => a.seat === s)) : [];
  const finished = latest.filter((a) => a.status === "done").length;

  const view = (a: Answer, isLead: boolean) => (
    <AnswerView key={a.id} answer={a} lead={isLead} team={a === verdict ? team : undefined}
      note={a === verdict ? undefined : question.notes.find((n) => n.seat === a.seat)}
      follows={settled && finished > 1 && a.id === question.carried}
      canFollow={settled && a.status === "done" && a.id !== question.carried}
      canRetry={last && !busy && a !== verdict}
      onRead={() => setReading(a === verdict ? "team" : a.seat)} onFollow={() => { setReading(null); onFollow(a.id); }} onAgain={() => { onAsk(a.seat); }}
      onStop={() => onStop(a.id)} onAddKey={onAddKey} onEnd={onEnd} />
  );

  return (
    <section className="round" data-last={last || undefined} data-alone={rest.length + missing.length === 0 || undefined}>
      <div className="asked" data-size={size(question.text)}>
        <h2 ref={asked} dir="auto" data-whole={whole || undefined} data-cut={(cut && !whole) || undefined}>{question.text}</h2>
        <SentFiles files={question.files} />
        {last && settled && !busy && finished > 1 && (
          <div className="gather">
            <button type="button" className={verdict?.status === "done" ? "again" : "main"} onClick={() => { setReading(null); onConfer(); }}><Together seats={team} size={20} />{verdict?.status === "done" ? "Work it out again" : "Work it out together"}</button>
            <Popover label="Who decides" trigger={<>{decider === "turns" ? "Decider: in turns" : `Decider: ${NAMES[decider]}`}<ChevronDown size={15} /></>}>
              {(close) => (
                <div className="menu small">
                  <button type="button" className="row" aria-pressed={decider === "turns"} onClick={() => { close(); onDecider("turns"); }}>
                    <span>Take turns<small>Claude and Gemini alternate</small></span>{decider === "turns" && <Check size={16} />}
                  </button>
                  {SEATS.map((s) => (
                    <button type="button" className="row" key={s} aria-pressed={s === decider} onClick={() => { close(); onDecider(s); }}>
                      <span className="with"><Mark seat={s} size={14} />{NAMES[s]}</span>{s === decider && <Check size={16} />}
                    </button>
                  ))}
                </div>
              )}
            </Popover>
          </div>
        )}
        {(cut || whole) && <button type="button" className="text" onClick={() => setWhole(!whole)}>{whole ? "Show less" : "Show the whole question"}</button>}
      </div>
      <div className="answers">
        <div className="paper">{lead ? view(lead, true) : <p className="aside">No answer was saved for this question.</p>}</div>
        {rest.length + missing.length > 0 && (
          <aside className="others" aria-label="Other answers">
            {rest.map((a) => view(a, false))}
            {missing.map((s) => <Unasked key={s} seat={s} onAsk={() => onAsk(s)} />)}
          </aside>
        )}
      </div>
    </section>
  );
}
