export type Seat = "local" | "claude" | "gemini";
export type Decider = "turns" | Seat;
export type Theme = "system" | "light" | "dark";
export const SEATS: Seat[] = ["claude", "gemini", "local"];
export const NAMES: Record<Seat, string> = { local: "Local", claude: "Claude", gemini: "Gemini" };

export type Chat = {
  id: number; title: string; local_only: number; seats: Seat[]; updated: string;
  claude_model: string; gemini_model: string; local_model: string;
};
export type Answer = {
  id: number; question_id: number; seat: Seat; model: string;
  status: "running" | "done" | "failed" | "stopped" | "interrupted";
  text: string; error: string | null; error_kind: string | null; warning: string | null;
  left_out: number; created: string; input_tokens: number; output_tokens: number; seconds: number;
};
export type Attached = { id: number; name: string; kind: "picture" | "text"; note: string };
export type Question = {
  id: number; chat_id: number; text: string; side_by_side: number; carried: number | null; answers: Answer[];
  files: Attached[]; notes: Answer[]; verdict: Answer | null;
};
export type Thread = { chat: Chat; questions: Question[] };
export type Status = {
  claude_limit: "normal" | "near" | "reached"; gemini_today: Record<string, number>; gemini_tier: string;
};
export type State = {
  chats: Chat[]; defaults: Record<Seat, string>; has_gemini_key: boolean; status: Status; theme: Theme; decider: Decider;
};
export type ModelList = { models: { name: string; note: string | null }[]; error: string | null };
export type Setup = { seats: Seat[]; localOnly: boolean; models: Record<Seat, string> };

export async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body === undefined || body instanceof Blob ? undefined : { "content-type": "application/json" },
      body: body === undefined || body instanceof Blob ? body : JSON.stringify(body),
    });
  } catch {
    throw new Error("Mantrana stopped responding. Close it and open it again.");
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    throw new Error(typeof detail === "string" ? detail : `Mantrana couldn't do that (error ${response.status}).`);
  }
  return data as T;
}

export function nice(model: string): string {
  const cloud = model.match(/^(claude|gemini)-(.+)$/);
  if (!cloud) return model.replace(/:latest$/, "");
  const words = cloud[2].replace(/-\d{8}$/, "").replace(/(\d)-(?=\d)/g, "$1.").split("-").filter(Boolean);
  return words.map((w) => w[0].toUpperCase() + w.slice(1)).join(" ") || model;
}

export function listed(seats: Seat[]): string {
  if (seats.length === 3) return "all three";
  return SEATS.filter((s) => seats.includes(s)).map((s) => NAMES[s]).join(" and ");
}
