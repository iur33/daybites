import { useRef, useState } from "react";
import { CalendarDays, Check, CopyPlus, Pencil, Plus, RotateCcw, Undo2, X } from "lucide-react";
import { dishSample } from "@/lib/dishes";
import { resizeFood, validServing } from "@/lib/draft-food";
import { normalized } from "@/lib/food-library";
import { mealName } from "@/lib/day-chat";
import { meals, offsetDay, type Meal, type Food } from "@/lib/journal";
import { foodBasis, sanityCheck } from "@/lib/meal-assist";
import type { DuplicatePair } from "@/lib/meal-duplicates";
import { DraftSummary } from "./DraftSummary";
import type { Snapshot } from "./useDraftHistory";

type Props = {
  draft: Snapshot;
  today: string;
  historical?: boolean;
  folded: boolean;
  toggle: () => void;
  busy: boolean;
  ready: boolean;
  duplicates: DuplicatePair[];
  candidates: { name: string }[];
  undo?: () => void;
  reset?: () => void;
  edit: (index: number, lookup?: boolean) => void;
  update: (foods: Food[], note: string) => void;
  choice: (name: string, value: string) => void;
  date: (day: string) => void;
  assign: (meal: Meal) => void;
  discard: () => void;
  save: () => void;
};

export function DraftEditor(props: Props) {
  const { draft, today, folded, duplicates, busy, update } = props;
  const { foods, meal, day, choices } = draft;
  const groups = meals.filter(m => foods.some(f => (f.mealHint ?? meal) === m.id));
  const [calendar, setCalendar] = useState(false);
  const [invalid, setInvalid] = useState(false);
  const canAdd = foods.length < 20;
  const title = !props.historical && day === today ? "今天" : day || "待选日期";
  function change(index: number, next: Food, note: string) {
    update(foods.map((item, i) => i === index ? next : item), note);
  }
  return <aside className="ticket" aria-label="待确认草稿">
    <DraftSummary foods={foods} date={title} folded={folded} toggle={props.toggle} />
    {!folded && <>
      <fieldset className="draft-tools" disabled={busy}>
        <button type="button" disabled={!canAdd} onClick={() => props.edit(-1)}>
          <Plus size={15} />添加</button>
        <button type="button" aria-expanded={calendar} onClick={() => setCalendar(!calendar)}>
          <CalendarDays size={15} />日期</button>
        <button type="button" disabled={!props.undo} onClick={props.undo}><Undo2 size={15} />撤销</button>
        <button type="button" disabled={!props.reset} onClick={props.reset}
          title="恢复这餐第一次生成的草稿"><RotateCcw size={15} />重置</button>
      </fieldset>
      {!day && <fieldset className="date-question" disabled={busy}>
        <legend>这餐是哪天吃的？</legend>
        <button type="button" onClick={() => props.date(offsetDay(today, -1))}>
          {props.historical ? offsetDay(today, -1) : "昨天（" + offsetDay(today, -1).slice(5) + "）"}</button>
        <button type="button" onClick={() => props.date(today)}>
          {props.historical ? today : "今天（" + today.slice(5) + "）"}</button>
      </fieldset>}
      {calendar && <label className="draft-date">用餐日期
        <input type="date" max={today} value={day} disabled={busy} onChange={e => {
          if (e.target.value && e.target.validity.valid) props.date(e.target.value);
        }} />
        <button type="button" onClick={() => setCalendar(false)}>收起</button>
      </label>}
      <div className="draft-items">
        <fieldset disabled={busy}>
        {foods.map((f, i) => {
          const selection = choices.find(c => c.name === f.name);
          return <div className="item" key={i + f.name}>
            <div>
              {groups.length > 1 &&
                <select aria-label={f.name + "的餐次"} value={f.mealHint ?? meal}
                  onChange={e => {
                    const value = e.target.value as Meal;
                    change(i, { ...f, mealHint: value }, f.name + "移至" + mealName(value));
                  }}>
                  {meals.map(m => <option key={m.id} value={m.id}>{m.label}</option>)}
                </select>}
              <button type="button" className="draft-name" aria-label={"编辑" + f.name}
                onClick={() => props.edit(i)}><b>{f.name}</b><Pencil size={13} /></button>
              {duplicates.some(pair => pair.index === i) && <span className="duplicate-flag">可能重复</span>}
              <div className="draft-extras">
              <details className="basis">
                <summary>{foodBasis(f)}</summary>
                <small>{f.note}{f.source === "label" && !f.fromLibrary && " · 确认记餐不会自动入库"}</small>
                <button type="button" className="draft-copy" disabled={!canAdd} onClick={() =>
                  update([...foods, { ...f, traceId: undefined }], "复制" + f.name)}>
                  <CopyPlus size={15} />复制一份</button>
              </details>
              {props.candidates.some(d => d.name === f.name) && foods.findIndex(x => x.name === f.name) === i &&
                <label className="dish-question">
                  <select className="dish-choice" aria-label={f.name + "要加入菜名词表吗？"}
                    value={selection ? (selection.fix ? "fix" : "name") : ""}
                    onChange={e => props.choice(f.name, e.target.value)}>
                    <option value="">仅记这餐</option><option value="name">记住菜名</option>
                    {dishSample(f) && foods.filter(x => normalized(x.name) === normalized(f.name)).length === 1 &&
                      <option value="fix">固定做法</option>}
                  </select>
                </label>}
              </div>
              {f.source === "estimate" && !f.catalog && !f.fromLibrary &&
                <button type="button" className="draft-lookup" onClick={() => props.edit(i, true)}
                  aria-label={"核对做法 " + f.name}>核对做法</button>}
              {sanityCheck(f) && <small className="check-note">{sanityCheck(f)}</small>}
            </div>
            <AmountInput food={f} invalid={setInvalid} update={next =>
              change(i, next, f.name + "改为" + next.amount + f.unit)} />
            {f.unit === "g" ? "克" : f.unit}
            <span>{f.nutrition.kcal === null ? "–" : Math.round(f.nutrition.kcal)} kcal</span>
            <button type="button" aria-label={"移除" + f.name}
              onClick={() => update(foods.filter((_, j) => i !== j), "移除" + f.name)}>
              <X size={16} />
            </button>
          </div>;
        })}
        </fieldset>
      </div>
      {invalid && <small role="alert">请填写有效份量。</small>}
      <fieldset className="draft-actions" disabled={busy}>
        <button type="button" onClick={props.discard}>放弃草稿</button>
        {groups.length === 1 && (
          <select aria-label="草稿餐次" value={groups[0].id} onChange={e => props.assign(e.target.value as Meal)}>
            {meals.map(m => <option key={m.id} value={m.id}>{m.label}</option>)}
          </select>
        )}
        <button type="button" className="confirm" disabled={!day || !props.ready || invalid}
          onClick={props.save}><Check size={17} />
          确认记入{groups.length > 1 ? groups.length + " 餐" : groups[0]?.label}
        </button>
      </fieldset>
    </>}
  </aside>;
}

// Commit one complete edit on blur. Partial digits never reach the server.
function AmountInput({ food, update, invalid }: {
  food: Food; update: (food: Food) => void; invalid: (value: boolean) => void;
}) {
  const [editing, set] = useState<string | null>(null);
  const cancelled = useRef(false);
  function valid(input: HTMLInputElement) {
    return input.value !== "" && input.validity.valid && validServing(resizeFood(food, input.valueAsNumber));
  }
  return <input type="number" inputMode="decimal" step="any" min="0.001" max="50000"
    aria-label={food.name + (food.unit === "g" ? "克重" : food.unit === "mL" ? "毫升数" : "份量")}
    value={editing ?? food.amount ?? ""}
    onFocus={e => { cancelled.current = false; e.currentTarget.select(); }}
    onChange={e => { set(e.target.value); invalid(!valid(e.target)); }}
    onBlur={e => {
      if (!cancelled.current && valid(e.target) && food.amount !== e.target.valueAsNumber)
        update(resizeFood(food, e.target.valueAsNumber));
      invalid(false);
      set(null);
    }}
    onKeyDown={e => {
      if (e.key === "Escape") cancelled.current = true;
      if (e.key === "Enter" || e.key === "Escape") e.currentTarget.blur();
    }} />;
}
