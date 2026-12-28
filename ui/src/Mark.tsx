import type { Seat } from "./api";

const SHAPES: Record<Seat, string> = {
  claude: "M12 2.6a9.4 9.4 0 1 1 0 18.8 9.4 9.4 0 0 1 0-18.8z",
  gemini: "M12 1.8 22.2 12 12 22.2 1.8 12z",
  local: "M3.4 20.8V11a8.6 8.6 0 0 1 17.2 0v9.8z",
};

export function Mark({ seat, size = 16, hollow, busy }: { seat: Seat; size?: number; hollow?: boolean; busy?: boolean }) {
  return (
    <svg className="mark" data-seat={seat} data-hollow={hollow || undefined} data-busy={busy || undefined}
      width={size} height={size} viewBox="0 0 24 24" aria-hidden="true"><path d={SHAPES[seat]} /></svg>
  );
}

export function Together({ size = 25, seats, hollow, busy }: { size?: number; seats: Seat[]; hollow?: boolean; busy?: boolean }) {
  const spots = ["translate(5.4 0) scale(.54)", "translate(0 11) scale(.54)", "translate(11 11) scale(.54)"];
  return (
    <svg className="mark" data-hollow={hollow || undefined} data-busy={busy || undefined} width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      {seats.map((s, i) => <path key={s} data-seat={s} d={SHAPES[s]} transform={spots[i]} />)}
    </svg>
  );
}

export function Marks({ seats, size }: { seats: Seat[]; size?: number }) {
  return <span className="marks">{seats.map((s) => <Mark key={s} seat={s} size={size} />)}</span>;
}
