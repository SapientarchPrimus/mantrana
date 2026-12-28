import { ArrowUp, Lock, LockOpen, Square } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  type Answer, call, type Chat, listed, NAMES, type Seat, type Setup, type State, type Status, type Thread,
} from "./api";
import { AttachButton, type Pending as PendingFile, PendingFiles } from "./Attach";
import { Bar, Chats } from "./Bar";
import { Dialog } from "./Dialog";
import { Marks } from "./Mark";
import { Gather, Members } from "./Members";
import { Round } from "./Round";

type Pending = { seats: Seat[]; text?: string; files?: PendingFile[]; questionId?: number; confer?: boolean };
type Open = { kind: "settings" } | { kind: "rename" | "delete"; chat: Chat };

const NARROW = 900;
const LONGEST = 400_000;
const MOST_FILES = 10;
const BIGGEST = 25 * 1024 * 1024;
const setupOf = (c: Chat): Setup => ({
  seats: c.seats, localOnly: !!c.local_only,
  models: { claude: c.claude_model, gemini: c.gemini_model, local: c.local_model },
});
const put = (list: Answer[], answer: Answer) => list.map((a) => (a.id === answer.id ? answer : a));
const chatOf = (c: Chat, s: Setup): Chat => ({
  ...c, seats: s.seats, claude_model: s.models.claude, gemini_model: s.models.gemini, local_model: s.models.local,
});

export function App() {
  const [state, setState] = useState<State | null>(null);
  const [thread, setThread] = useState<Thread | null>(null);
  const [fresh, setFresh] = useState<Setup | null>(null);
  const [draft, setDraft] = useState("");
  const [held, setHeld] = useState<Record<number, PendingFile[]>>({});
  const [over, setOver] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [dialog, setDialog] = useState<Open | null>(null);
  const [ask, setAsk] = useState<Pending | null>(null);
  const [drawer, setDrawer] = useState(false);
  const [sending, setSending] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const dock = useRef<HTMLDivElement>(null);
  const place = useRef(0);
  const fileKey = useRef(0);
  const drafts = useRef(new Map<number, string>());
  const edits = useRef(0);
  const leaving = useRef(new Set<number>());
  const saving = useRef<Promise<unknown>>(Promise.resolve());
  const busy = useRef(false);
  const warned = useRef(false);

  const chat = thread?.chat;
  const setup = chat ? setupOf(chat) : fresh;
  const questions = thread?.questions ?? [];
  const running = questions.some((q) => [...q.answers, ...q.notes, ...(q.verdict ? [q.verdict] : [])].some((a) => a.status === "running"));
  const many = questions.flatMap((q) => q.answers).filter((a) => a.status === "running").length > 1;
  const files = held[chat?.id ?? 0] ?? [];
  const reading = files.some((f) => !f.id && !f.error);
  const newest = questions.at(-1)?.id;

  const attempt = useCallback(async (work: () => Promise<void>) => {
    setProblem(null);
    try { await work(); } catch (e) { setProblem((e as Error).message); }
  }, []);
  const refresh = useCallback(async () => {
    const next = await call<State>("GET", "/state");
    setState(next);
    return next;
  }, []);
  const reload = useCallback(async (id: number) => {
    await saving.current;
    const here = place.current, before = edits.current;
    const next = await call<Thread>("GET", `/chats/${id}`);
    if (place.current !== here) return;
    setThread((old) => (old?.chat.id !== id ? old : edits.current === before ? next : { ...next, chat: old.chat }));
  }, []);

  const write = (text: string) => { setDraft(text); drafts.current.set(chat?.id ?? 0, text); };
  const arrive = (id: number) => {
    if (innerWidth <= NARROW) setDrawer(false);
    setDraft(drafts.current.get(id) ?? "");
    setProblem(null);
    box.current?.focus();
  };
  const start = (from: State) => {
    place.current += 1;
    setThread(null);
    setFresh((old) => ({ seats: old && !old.localOnly ? old.seats : from.chats.find((c) => !c.local_only)?.seats ?? ["local"], localOnly: false, models: from.defaults }));
    arrive(0);
  };
  const open = (id: number) => attempt(async () => {
    const here = ++place.current;
    const next = await call<Thread>("GET", `/chats/${id}`).catch(async (e: Error) => { await refresh().catch(() => {}); throw e; });
    if (place.current !== here) return;
    setThread(next);
    arrive(id);
  });

  useEffect(() => { attempt(async () => start(await refresh())); }, []);
  useEffect(() => { if (state) document.documentElement.dataset.theme = state.theme; }, [state?.theme]);
  useEffect(() => {
    if (!state) return;
    const scheme = matchMedia("(prefers-color-scheme: dark)");
    const repaint = () => { call("PUT", "/theme", { theme: state.theme }).catch(() => {}); };
    scheme.addEventListener("change", repaint);
    return () => scheme.removeEventListener("change", repaint);
  }, [state?.theme]);
  useEffect(() => {
    const withFiles = (e: DragEvent) => !!e.dataTransfer?.types.includes("Files");
    const field = (e: DragEvent) => e.target instanceof HTMLTextAreaElement || e.target instanceof HTMLInputElement;
    const drag = (e: DragEvent) => {
      if (withFiles(e) || !field(e)) e.preventDefault();
      if (withFiles(e)) setOver(!document.querySelector("dialog[open]"));
    };
    const leave = (e: DragEvent) => { if (!e.relatedTarget) setOver(false); };
    const drop = (e: DragEvent) => {
      if (withFiles(e) || !field(e)) e.preventDefault();
      setOver(false);
      if (withFiles(e) && !document.querySelector("dialog[open]")) attachNow.current([...e.dataTransfer!.files]);
    };
    addEventListener("dragover", drag); addEventListener("dragleave", leave); addEventListener("drop", drop);
    return () => { removeEventListener("dragover", drag); removeEventListener("dragleave", leave); removeEventListener("drop", drop); };
  }, []);
  useLayoutEffect(() => {
    const el = scroller.current;
    const last = el?.querySelector<HTMLElement>(".round:last-child");
    if (el && last) el.scrollTop = last.offsetTop;
  }, [chat?.id, newest]);
  useLayoutEffect(() => {
    const el = box.current;
    if (el) { el.style.height = "auto"; el.style.height = `${Math.min(el.scrollHeight, innerHeight * 0.3)}px`; }
  }, [draft, chat?.id, !!setup]);

  useLayoutEffect(() => {
    const el = dock.current;
    if (!el) return;
    const fit = () => el.parentElement!.style.setProperty("--dock", `${el.offsetHeight}px`);
    fit();
    const watch = new ResizeObserver(fit);
    watch.observe(el);
    return () => watch.disconnect();
  }, [chat?.id, !!setup]);

  function attach(chosen: File[]) {
    const at = chat?.id ?? 0;
    const room = MOST_FILES - files.length;
    if (chosen.length > room) setProblem(`You can attach up to ${MOST_FILES} files to one question.`);
    const added = chosen.slice(0, Math.max(room, 0)).map((file) => ({
      file, item: { key: ++fileKey.current, name: file.name || "Pasted picture.png", url: file.type.startsWith("image/") ? URL.createObjectURL(file) : undefined } as PendingFile,
    }));
    if (!added.length) return;
    setHeld((h) => ({ ...h, [at]: [...(h[at] ?? []), ...added.map((a) => a.item)] }));
    const mark = (key: number, found: Partial<PendingFile>) => setHeld((h) => (
      Object.fromEntries(Object.entries(h).map(([id, list]) => [id, list.map((f) => (f.key === key ? { ...f, ...found } : f))]))
    ));
    for (const { file, item } of added) {
      if (file.size > BIGGEST) { mark(item.key, { error: "Larger than 25 MB" }); continue; }
      call<{ id: number; note: string }>("POST", `/files?name=${encodeURIComponent(item.name)}`, file)
        .then((r) => mark(item.key, { id: r.id, note: r.note })).catch((e: Error) => mark(item.key, { error: e.message }));
    }
    box.current?.focus();
  }
  const attachNow = useRef(attach);
  attachNow.current = attach;
  const detach = (key: number) => {
    const gone = files.find((f) => f.key === key);
    if (gone?.id) call("DELETE", `/files/${gone.id}`).catch(() => {});
    if (gone?.url) URL.revokeObjectURL(gone.url);
    setHeld((h) => ({ ...h, [chat?.id ?? 0]: files.filter((f) => f.key !== key) }));
    box.current?.focus();
  };

  function change(next: Partial<Setup>) {
    if (!setup) return;
    const merged = { ...setup, ...next };
    box.current?.focus();
    if (!chat) { setFresh(merged); return; }
    const id = chat.id;
    edits.current += 1;
    setThread((t) => (t?.chat.id === id ? { ...t, chat: chatOf(t.chat, merged) } : t));
    const send = () => call<Chat>("PATCH", `/chats/${id}`, {
      seats: merged.seats, claude_model: merged.models.claude, gemini_model: merged.models.gemini, local_model: merged.models.local,
    });
    const saved = saving.current.then(send, send);
    saving.current = saved.then(() => refresh()).catch(() => {});
    attempt(async () => { await saved.catch(async (e: Error) => { await reload(id); throw e; }); });
  }

  async function submit(work: Pending, sure = false) {
    if (!setup || busy.current) return;
    const limit = state?.status.claude_limit ?? "normal";
    if (work.seats.includes("claude") && !sure && (limit === "reached" || (limit === "near" && !warned.current))) { setAsk(work); return; }
    if (sure) warned.current = true;
    busy.current = true;
    setSending(true);
    const here = place.current;
    const from = chat?.id ?? 0;
    const fresh = work.text !== undefined;
    if (fresh) { setDraft(""); drafts.current.delete(from); setHeld((h) => ({ ...h, [from]: [] })); }
    let made: number | null = null;
    await attempt(async () => {
      try {
        await saving.current;
        let next: Thread;
        if (work.confer) {
          next = await call<Thread>("POST", `/questions/${work.questionId}/confer`, { judge: work.seats[0] ?? "turns" });
        } else if (work.questionId) {
          next = await call<Thread>("POST", `/questions/${work.questionId}/answers`, { seat: work.seats[0] });
        } else {
          const id = from || (made = (await call<Chat>("POST", "/chats", { local_only: setup.localOnly, seats: work.seats, models: setup.models })).id);
          next = await call<Thread>("POST", `/chats/${id}/questions`, { text: work.text, seats: work.seats, files: (work.files ?? []).flatMap((f) => f.id ?? []) });
          made = null;
        }
        if (place.current === here) setThread(next);
      } catch (e) {
        if (made) await call("DELETE", `/chats/${made}`).catch(() => {});
        if (fresh) {
          if (work.files?.length) setHeld((h) => ({ ...h, [from]: [...work.files!, ...(h[from] ?? [])] }));
          const kept = [work.text, drafts.current.get(from)].filter(Boolean).join("\n\n");
          drafts.current.set(from, kept);
          if (place.current === here) setDraft(kept);
        }
        if (from && place.current === here) await reload(from).catch(() => {});
        throw e;
      } finally { busy.current = false; setSending(false); }
      await refresh();
    });
  }
  const tooLong = draft.length > LONGEST;
  const ready = (!!draft.trim() || files.some((f) => f.id)) && !tooLong && !reading && !files.some((f) => f.error);
  const send = () => { if (ready && !running && setup) submit({ seats: setup.seats, text: draft, files }); };

  const ended = (answer: Answer | null, status?: Status) => {
    if (status) setState((s) => s && { ...s, status });
    if (!chat || leaving.current.has(chat.id)) return;
    if (answer) {
      setThread((t) => t && { ...t, questions: t.questions.map((q) => (q.id !== answer.question_id ? q : {
        ...q, answers: put(q.answers, answer), notes: put(q.notes, answer), verdict: q.verdict?.id === answer.id ? answer : q.verdict,
      })) });
    }
    reload(chat.id).catch((e: Error) => { if (!answer) setProblem(e.message); });
  };

  if (!state || !setup) {
    return (
      <main className="boot">
        <Marks seats={["claude", "gemini", "local"]} size={30} />
        {problem && <><p>{problem}</p><button type="button" className="main" onClick={() => location.reload()}>Try again</button></>}
      </main>
    );
  }
  const freeGemini = setup.seats.includes("gemini") && state.status.gemini_tier === "free" && state.has_gemini_key;
  const rename = (c: Chat) => setDialog({ kind: "rename", chat: c });
  const remove = (c: Chat) => setDialog({ kind: "delete", chat: c });
  const settings = () => setDialog({ kind: "settings" });

  const composer = (
    <div className="dock" ref={dock}>
      {problem && <p className="banner" role="alert"><span>{problem}</span><button type="button" onClick={() => setProblem(null)}>Dismiss</button></p>}
      <form className="desk" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <PendingFiles files={files} onRemove={detach} />
        <textarea ref={box} rows={chat ? 1 : 3} value={draft} autoFocus dir="auto" aria-label="Your question"
          placeholder={chat ? "Ask a follow-up" : "What's on your mind?"} onChange={(e) => write(e.target.value)}
          onPaste={(e) => { const pasted = [...e.clipboardData.files]; if (pasted.length && !e.clipboardData.types.includes("text/plain")) { e.preventDefault(); attach(pasted); } }}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }} />
        {tooLong && <p className="problem">This is too long to send. Cut it to {LONGEST.toLocaleString("en-IN")} characters or fewer.</p>}
        <div className="desk-row">
          <AttachButton onFiles={attach} disabled={files.length >= MOST_FILES} />
          <Members setup={setup} state={state} onAddKey={settings}
            onSeats={(seats) => change({ seats })}
            onModel={(seat, model) => change({ models: { ...setup.models, [seat]: model } })}
            onDefault={(seat, model) => attempt(async () => { await call("PUT", "/defaults", { seat, model }); await refresh(); })} />
          {running ? (
            <button type="button" className="go" onClick={() => attempt(async () => { await call("POST", `/chats/${chat!.id}/stop`); await reload(chat!.id); })}>
              <Square size={13} fill="currentColor" />{many ? "Stop all" : "Stop"}
            </button>
          ) : (
            <button type="submit" className="go" disabled={!ready || sending} aria-label={`Ask ${listed(setup.seats)}`} title={files.some((f) => f.error) ? "Remove the attachment that couldn't be read first" : `Ask ${listed(setup.seats)}`}>{reading ? "Reading" : "Ask"}<ArrowUp size={17} /></button>
          )}
        </div>
      </form>
      <div className="under">
        {chat ? setup.localOnly && <span><Lock size={14} />Local only: nothing here leaves your laptop</span> : (
          <button type="button" className="lock" aria-pressed={setup.localOnly}
            onClick={() => change(setup.localOnly ? { localOnly: false } : { localOnly: true, seats: ["local"] })}>
            {setup.localOnly ? <Lock size={14} /> : <LockOpen size={14} />}
            {setup.localOnly ? "Local only: nothing here will leave your laptop" : "Make this chat Local only"}
          </button>
        )}
        {setup.seats.includes("claude") && state.status.claude_limit !== "normal" && <span>{state.status.claude_limit === "near" ? "Claude is close to your plan limit" : "Claude's plan limit was reached"}</span>}
        {freeGemini && <span>On a free key, Google may use what you send to Gemini</span>}
      </div>
    </div>
  );

  return (
    <div className="app">
      <Bar theme={state.theme} chat={chat} plain={questions.length === 1 && questions[0].text.replace(/\s+/g, " ").startsWith(chat!.title.replace(/\.\.\.$/, ""))} chatsOpen={drawer} onNew={() => start(state)} onChats={() => setDrawer(!drawer)}
        onTheme={(theme) => attempt(async () => { await call("PUT", "/theme", { theme }); setState((s) => s && { ...s, theme }); })}
        onSettings={settings} onRename={rename} onDelete={remove} />
      <div className="under-bar">
        {drawer && <Chats chats={state.chats} current={chat?.id} onOpen={open} onClose={() => setDrawer(false)} onRename={rename} onDelete={remove} />}
        {drawer && <div className="shade" onClick={() => setDrawer(false)} />}
        {!chat ? (
          <main className="home">
            <div className="home-in">
              <h1>Who should answer?</h1>
              <Gather setup={setup} hasKey={state.has_gemini_key} onAddKey={settings} onSeats={(seats) => change({ seats })} />
                            {composer}
              {state.chats.length > 0 && (
                <section className="recent" aria-label="Recent chats">
                  <h2>Pick up where you left off</h2>
                  {state.chats.slice(0, 5).map((c) => (
                    <button type="button" key={c.id} onClick={() => open(c.id)}><span title={c.title}>{c.title}</span><Marks seats={c.seats} size={12} /></button>
                  ))}
                </section>
              )}
            </div>
          </main>
        ) : (
          <main className="talk">
            <div className="scroll" key={chat.id} ref={scroller}>
              {questions.map((q, i) => (
                <Round key={q.id} question={q} last={i === questions.length - 1} busy={running || sending} localOnly={setup.localOnly} decider={state.decider}
                  onConfer={() => submit({ seats: state.decider === "turns" ? [] : [state.decider], questionId: q.id, confer: true })}
                  onDecider={(judge) => attempt(async () => { await call("PUT", "/decider", { judge }); await refresh(); })}
                  onAsk={(seat) => submit({ seats: [seat], questionId: q.id })}
                  onStop={(id) => attempt(async () => { await call("POST", `/answers/${id}/stop`); })}
                  onFollow={(id) => attempt(async () => {
                    const next = await call<Thread>("PUT", `/questions/${q.id}/chosen`, { answer: id });
                    setThread((t) => (t?.chat.id === next.chat.id ? next : t));
                  })}
                  onEnd={ended} onAddKey={settings} />
              ))}
            </div>
            {composer}
          </main>
        )}
      </div>

      {over && <div className="drop-here"><p>Drop to attach</p></div>}
      {dialog?.kind === "settings" && <SettingsDialog state={state} onClose={() => setDialog(null)} onChanged={refresh} />}
      {dialog?.kind === "rename" && (
        <RenameDialog title={dialog.chat.title} onClose={() => setDialog(null)} onSave={async (title) => {
          const saved = await call<Chat>("PATCH", `/chats/${dialog.chat.id}`, { title });
          setThread((t) => (t?.chat.id === saved.id ? { ...t, chat: { ...t.chat, title: saved.title } } : t));
          setDialog(null);
          await refresh();
        }} />
      )}
      {dialog?.kind === "delete" && (
        <Dialog title="Delete this chat?" onClose={() => setDialog(null)}>
          <p>"{dialog.chat.title}" and its answers will be deleted from this laptop. This can't be undone.</p>
          <div className="actions">
            <button type="button" autoFocus onClick={() => setDialog(null)}>Keep chat</button>
            <button type="button" className="danger" onClick={() => {
              const gone = dialog.chat.id;
              setDialog(null);
              attempt(async () => {
                leaving.current.add(gone);
                try { await call("DELETE", `/chats/${gone}`); } catch (e) { leaving.current.delete(gone); throw e; }
                drafts.current.delete(gone);
                const next = await refresh();
                if (chat?.id === gone) start(next);
              });
            }}>Delete chat</button>
          </div>
        </Dialog>
      )}
      {ask && (
        <Dialog title={state.status.claude_limit === "near" ? "Claude is close to your plan limit" : "Claude's plan limit was reached"} onClose={() => setAsk(null)}>
          <p>Mantrana shares this allowance with your normal Claude chats.{state.status.claude_limit === "near" && " You won't be asked again until you reopen Mantrana."}</p>
          <div className="actions">
            <button type="button" onClick={() => setAsk(null)}>Cancel</button>
            {ask.seats.length > 1 && (
              <button type="button" onClick={() => { const work = ask; setAsk(null); submit({ ...work, seats: work.seats.filter((s) => s !== "claude") }); }}>Ask {listed(ask.seats.filter((s) => s !== "claude"))} only</button>
            )}
            <button type="button" className="main" onClick={() => { const work = ask; setAsk(null); submit(work, true); }}>{ask.seats.length > 1 ? "Ask Claude too" : "Ask Claude anyway"}</button>
          </div>
        </Dialog>
      )}
    </div>
  );
}

function RenameDialog({ title, onSave, onClose }: { title: string; onSave: (t: string) => Promise<void>; onClose: () => void }) {
  const [value, setValue] = useState(title);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function save() {
    setBusy(true); setError(null);
    try { await onSave(value.trim()); } catch (e) { setError((e as Error).message); setBusy(false); }
  }
  return (
    <Dialog title="Rename chat" onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); if (value.trim() && !busy) save(); }}>
        <input value={value} maxLength={120} onChange={(e) => setValue(e.target.value)} aria-label="Chat name" autoFocus onFocus={(e) => e.target.select()} />
        {error && <p className="problem" role="alert">{error}</p>}
        <div className="actions">
          <button type="button" onClick={onClose}>Cancel</button>
          <button type="submit" className="main" disabled={!value.trim() || busy}>Rename</button>
        </div>
      </form>
    </Dialog>
  );
}

function SettingsDialog({ state, onClose, onChanged }: { state: State; onClose: () => void; onChanged: () => Promise<unknown> }) {
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  async function save() {
    setBusy(true); setError(null); setSaved(null);
    try {
      const r = await call<{ checked: boolean; ending: string }>("POST", "/key/gemini", { key: value });
      setValue("");
      setSaved(r.checked
        ? `Google accepted the key ending in ${r.ending}, and it's saved.`
        : `Saved the key ending in ${r.ending}, but Google didn't reply, so it hasn't been checked.`);
      await onChanged();
    } catch (e) { setError((e as Error).message); }
    setBusy(false);
  }
  return (
    <Dialog title="Settings" onClose={onClose}>
      <h3>Gemini key</h3>
      <p>{state.has_gemini_key ? "A key is saved. Paste another to replace it." : "Paste a key from Google AI Studio."} Mantrana checks it with Google and keeps it in Windows Credential Manager.</p>
      <form className="inline" onSubmit={(e) => { e.preventDefault(); if (value.trim() && !busy) save(); }}>
        <input type="password" autoComplete="off" value={value} onChange={(e) => setValue(e.target.value)} aria-label="Gemini API key" placeholder="Gemini API key" />
        <button type="submit" className="main" disabled={!value.trim() || busy}>{busy ? "Checking" : "Save key"}</button>
      </form>
      {error && <p className="problem" role="alert">{error}</p>}
      {saved && <p role="status">{saved}</p>}
      <div className="actions"><button type="button" onClick={onClose}>Done</button></div>
    </Dialog>
  );
}
