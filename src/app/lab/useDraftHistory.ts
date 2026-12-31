import { useMemo, useState } from "react";
import type { DraftSpec } from "@/client/task-api";

export type Snapshot = Omit<DraftSpec, "sample">;

export function visibleDraft({ day, meal, foods, choices }: Snapshot): Snapshot {
  return { day, meal, foods, choices };
}

type Timeline = { window: string; first?: Snapshot; past: Snapshot[] };

// Only visible fields go into undo. Original images, contribution consent and
// private text stay with the current task and never enter local storage.
export function useDraftHistory(today: string, current?: DraftSpec) {
  const empty = { window: today, past: [] };
  const [timeline, set] = useState<Timeline>(empty);
  const { past, first } = timeline.window === today ? timeline : { ...empty, first: undefined };
  const snapshot = useMemo(() => current && visibleDraft(current), [current]);
  const canReset = useMemo(() => !!first && JSON.stringify(first) !== JSON.stringify(snapshot), [first, snapshot]);

  function begin(origin?: Snapshot) {
    set({ ...empty, first: origin && visibleDraft(origin) });
  }
  function remember() {
    if (!snapshot) return;
    set({ window: today, first: first ?? snapshot, past: [...past.slice(-19), snapshot] });
  }
  function undo() {
    const latest = past.at(-1);
    if (latest) set({ window: today, first, past: past.slice(0, -1) });
    return latest;
  }
  function reset() {
    if (first) remember();
    return first;
  }
  return {
    begin, remember, undo, reset, canUndo: !!past.length,
    canReset,
  };
}
