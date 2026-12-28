import { Check, ChevronRight, Copy, CornerDownRight, RotateCcw, Square } from "lucide-react";
import { memo, useEffect, useLayoutEffect, useRef, useState } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { type Answer, NAMES, nice, type Seat, type Status } from "./api";
import { Mark, Together } from "./Mark";

const PAINT_EVERY = 80;

function within(link: HTMLElement, id: string) {
  link.closest(".prose")?.querySelector(`[id="${CSS.escape(decodeURIComponent(id))}"]`)?.scrollIntoView({ block: "center" });
}

const Prose = memo(function Prose({ text }: { text: string }) {
  return (
    <div className="prose" dir="auto">
      <Markdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ href, children }) => href?.startsWith("#")
            ? <a href={href} onClick={(e) => { e.preventDefault(); within(e.currentTarget, href.slice(1)); }}>{children}</a>
            : <a href={href} target="_blank" rel="noreferrer noopener" title={href}>{children}</a>,
          img: ({ alt }) => <em>[Image not loaded: {alt || "no description"}]</em>,
          table: ({ children }) => <div className="table" tabIndex={0}><table>{children}</table></div>,
        }}
      >
        {text}
      </Markdown>
    </div>
  );
});

function useLive(answer: Answer, onEnd: (answer: Answer | null, status?: Status) => void) {
  const [text, setText] = useState(answer.text);
  const [note, setNote] = useState<string | null>(null);
  const [phase, setPhase] = useState("waiting");
  const [seconds, setSeconds] = useState(0);
  const [lost, setLost] = useState(false);
  const running = answer.status === "running";
  const end = useRef(onEnd);
  end.current = onEnd;

  useEffect(() => {
    if (!running) return;
    let whole = "";
    let paint = 0, missing = 0;
    const show = () => { paint ||= window.setTimeout(() => { paint = 0; setText(whole); }, PAINT_EVERY); };
    const source = new EventSource(`/api/answers/${answer.id}/events`);
    source.onopen = () => { clearTimeout(missing); missing = 0; whole = ""; setLost(false); };
    source.onerror = () => {
      missing ||= window.setTimeout(() => setLost(true), 4000);
      if (source.readyState === EventSource.CLOSED) end.current(null);
    };
    source.onmessage = (message) => {
      const event = JSON.parse(message.data);
      if (event.type === "text") { whole += event.text; show(); }
      if (event.type === "reset") { whole = ""; show(); }
      if (event.type === "phase") { setPhase(event.phase); setNote(event.note); }
      if (event.type === "end") { source.close(); end.current(event.answer, event.status); }
    };
    const started = Date.parse(answer.created) || Date.now();
    const tick = () => setSeconds(Math.max(0, Math.floor((Date.now() - started) / 1000)));
    tick();
    const timer = setInterval(tick, 1000);
    return () => { source.close(); clearInterval(timer); clearTimeout(paint); clearTimeout(missing); };
  }, [answer.id, running]);

  return { running, text: running ? text : answer.text, note, phase, seconds, lost };
}

function CopyButton({ text, name }: { text: string; name: string }) {
  const [state, setState] = useState<"" | "copied" | "failed">("");
  useEffect(() => { if (state) { const t = setTimeout(() => setState(""), 1800); return () => clearTimeout(t); } }, [state]);
  async function copy() {
    try { await navigator.clipboard.writeText(text); setState("copied"); }
    catch { setState("failed"); }
  }
  return (
    <button type="button" className="text quiet" aria-label={`Copy ${name}'s answer`} title="Copy" onClick={copy}>
      {state === "copied" ? <Check size={16} /> : <Copy size={16} />}
      <span role="status">{state === "copied" ? "Copied" : state === "failed" ? "Couldn't copy" : "Copy"}</span>
    </button>
  );
}

type Props = {
  answer: Answer; lead: boolean; team?: Seat[]; note?: Answer; follows: boolean; canFollow: boolean; canRetry: boolean;
  onRead: () => void; onFollow: () => void; onAgain: () => void; onStop: () => void; onAddKey: () => void;
  onEnd: (answer: Answer | null, status?: Status) => void;
};

export function AnswerView({ answer, lead, team, note: remark, follows, canFollow, canRetry, onRead, onFollow, onAgain, onStop, onAddKey, onEnd }: Props) {
  const { running, text, note, phase, seconds, lost } = useLive(answer, onEnd);
  const [cut, setCut] = useState(false);
  const body = useRef<HTMLDivElement>(null);
  const name = team ? "Together" : NAMES[answer.seat];
  const needsKey = answer.error_kind === "setup" && answer.seat === "gemini";

  useLayoutEffect(() => {
    const el = body.current;
    if (lead || !el) { setCut(false); return; }
    const measure = () => setCut(el.scrollHeight > el.clientHeight + 4);
    measure();
    const watch = new ResizeObserver(measure);
    watch.observe(el);
    if (el.firstElementChild) watch.observe(el.firstElementChild);
    return () => watch.disconnect();
  }, [lead, !text]);

  const waiting = running && phase !== "writing";
  const hollow = waiting || (!running && answer.status !== "done");
  const state = running
    ? phase === "writing" ? "Writing" : `${seconds} s`
    : answer.status === "done" ? `${answer.seconds.toFixed(answer.seconds < 10 ? 1 : 0)} s`
      : { failed: "Didn't answer", stopped: "Stopped", interrupted: "Interrupted", running: "" }[answer.status];

  return (
    <article className={lead ? "lead" : "voice"} data-seat={team ? undefined : answer.seat} data-team={team ? true : undefined} data-status={answer.status} aria-label={`${name}'s answer`}>
      <header>
        {team
          ? <Together seats={team} size={lead ? 30 : 26} hollow={hollow} busy={waiting} />
          : <Mark seat={answer.seat} size={lead ? 25 : 22} hollow={hollow} busy={waiting} />}
        <b>{name}</b><span className="model" title={answer.model}>{team ? `${NAMES[answer.seat]} ${answer.status === "done" ? "decided" : "decides"}` : nice(answer.model)}</span><span className="state">{state}</span>
      </header>
      <div className="body" ref={body} data-cut={cut || undefined}>
        {text && <Prose text={text} />}
        {running && !text && !note && !lost && <p className="aside">Thinking</p>}
        {running && (lost || note) && <p className="aside" role="status">{lost ? "Lost contact with Mantrana. Close it and open it again." : note}</p>}
        {!running && !text && answer.status === "done" && <p className="aside">{name} sent back an empty answer.</p>}
      </div>
      {answer.status === "failed" && <p className="problem" role="alert">{needsKey ? "Gemini needs a key before it can answer." : answer.error}</p>}
      {answer.status === "interrupted" && <p className="aside">Mantrana closed before this answer finished.</p>}
      {answer.warning && <p className="aside">{answer.warning}</p>}
      {answer.left_out > 0 && (
        <p className="aside">To fit this model, {answer.left_out === 1 ? "the oldest exchange was" : `the ${answer.left_out} oldest exchanges were`} left out.</p>
      )}
      {remark && <Remark note={remark} onEnd={onEnd} />}
      <footer>
        {cut && <button type="button" className="text strong" onClick={onRead}>Read all of it</button>}
        {running && <button type="button" className="text" onClick={onStop}><Square size={13} />{team ? "Stop" : `Stop ${name}`}</button>}
        {!running && needsKey && <button type="button" className="text strong" onClick={onAddKey}>Add key</button>}
        {follows && <span className="follows"><CornerDownRight size={16} />Continuing from this</span>}
        {canFollow && <button type="button" className="text" onClick={onFollow}><CornerDownRight size={16} />Continue from this</button>}
        {!running && answer.text && <CopyButton text={answer.text} name={name} />}
        {canRetry && <button type="button" className="text quiet" aria-label={`Ask ${name} again`} title="Ask again" onClick={onAgain}><RotateCcw size={15} /><span>Ask again</span></button>}
      </footer>
    </article>
  );
}

function Remark({ note, onEnd }: { note: Answer; onEnd: Props["onEnd"] }) {
  const { running, text } = useLive(note, onEnd);
  if (running) return <p className="remark-wait">{text ? "Writing notes on the others" : "Reading the others' answers"}</p>;
  if (!text || note.status !== "done") return <p className="remark-wait">{note.status === "stopped" ? "Stopped before checking the others" : `Couldn't check the others${note.error ? `. ${note.error}` : ""}`}</p>;
  return <details className="remark"><summary><ChevronRight size={15} />What {NAMES[note.seat]} said about the others</summary><Prose text={text} /></details>;
}

export function Unasked({ seat, onAsk }: { seat: Seat; onAsk: () => void }) {
  return (
    <button type="button" className="unasked" data-seat={seat} onClick={onAsk}>
      <Mark seat={seat} size={22} hollow />Ask {NAMES[seat]} too
    </button>
  );
}
