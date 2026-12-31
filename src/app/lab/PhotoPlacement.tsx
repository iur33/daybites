import { useState } from "react";
import type { RuntimeTask } from "@/client/task-api";
import { mealName } from "@/lib/day-chat";
import { meals, type Entry, type Meal } from "@/lib/journal";
import { Sheet } from "@/components/ui";

type Props = {
  entries: Entry[];
  pending: RuntimeTask[];
  count: number;
  duplicate: boolean;
  busy: boolean;
  merge: (other: RuntimeTask) => Promise<void>;
  assign: (day: string, meal: Meal) => void;
};

// Never infer which task or meal the user means from recency or visual similarity.
export function PhotoPlacement({ entries, pending, count, duplicate, busy, merge, assign }: Props) {
  const [open, setOpen] = useState(false);
  const [decision, decide] = useState("");
  const drafts = pending.flatMap(task => {
    const d = task.result.display;
    const draft = d?.heldDraft ?? (d?.operation === "save" ? d : undefined);
    if (!draft?.foods?.length || !draft.meal ||
        !["awaiting_confirmation", "waiting_input"].includes(task.status)) return [];
    const meal = draft.foods[0].mealHint ?? draft.meal;
    if (draft.foods.some(f => (f.mealHint ?? draft.meal) !== meal)) return [];
    return [{task, foods: draft.foods, meal, day: draft.day}];
  });
  const recorded = [...new Set(entries.map(e => e.day))].sort().reverse().flatMap(day =>
    meals.flatMap(({id:meal}) => {
      const names = entries.filter(e => e.day === day && e.meal === meal).map(e => e.name);
      return names.length ? [{day, meal, names}] : [];
    }));
  if (!drafts.length && !recorded.length && !duplicate) return null;
  return <div className="photo-placement">
    {decision ? <span>{decision}</span> :
      <button type="button" disabled={busy} onClick={() => decide("单独记餐 · 待确认")}>作为新的一餐</button>}
    {duplicate && !decision && <small>可能重复</small>}
    {(drafts.length > 0 || recorded.length > 0) &&
      <button type="button" disabled={busy} onClick={() => setOpen(true)}>补充上一餐</button>}
    {open && <Sheet title="补充到哪一餐？" busy={busy} error="" close={() => setOpen(false)}>
      <div className="photo-targets">
        {drafts.length > 0 && <>
          <b>合并到待确认草稿</b>
          <p>保留两份草稿中的全部菜品。请移除重复项，再确认记入。</p>
          {drafts.map(({task, foods, day, meal}) => <button key={task.taskId}
            disabled={busy || count + foods.length > 20}
            onClick={() => { setOpen(false); void merge(task); }}>
            {day || "待选日期"} · {mealName(meal)} · {foods.map(f => f.name).join("、")}
            {count + foods.length > 20 && "（合计超过 20 项）"}
          </button>)}
        </>}
        {recorded.length > 0 && <>
          <b>补记到已入账的餐次</b>
          <p>只添加这张草稿上的食物。要调整已记份量，请在「今日目标」里修改原记录。</p>
          {recorded.map(({day, meal, names}) => <button key={day+meal} disabled={busy}
            onClick={() => {
              assign(day, meal);
              decide("补记 · 请移除重复项");
              setOpen(false);
            }}>{day} · {mealName(meal)} · {names.join("、")}</button>)}
        </>}
      </div>
    </Sheet>}
  </div>;
}
