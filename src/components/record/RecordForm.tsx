import { useEffect, useRef, useState } from "react";
import { analysisPolicy } from "@/lib/analysis-policy";
import { Calculator, Check, PenLine, Sparkles } from "lucide-react";
import { beforePhotos, type PhotoCache } from "@/client/photos";
import type { Action, Exchange, ImageRole, JournalApi, Photos } from "@/lib/contracts";
import { ResearchNote } from "../ResearchNote";
import { nextAmount, shortDate, type Entry, type LedgerView, type Meal, type Proposal } from "@/lib/journal";
import { amountText, mealName } from "@/lib/presentation";
import { FoodEditor, MealPicker } from "./FoodEditor";
import { PhotoPicker } from "./PhotoPicker";

type Selection = Extract<Proposal, { kind: "select" }>;
export function RecordForm({ view, initialMeal, amend, api, run, save, settle, cache, busy, resetError }: {
  view: LedgerView; initialMeal: Meal; amend: boolean; api: JournalApi;
  run: (operation: () => Promise<void>) => void; save: (action: Action) => Promise<void>;
  settle: (day: string) => Promise<void>; cache: PhotoCache; busy: boolean; resetError: () => void;
}) {
  const [meal, setMeal] = useState(initialMeal);
  const [manual, setManual] = useState(false);
  const [trial, setTrial] = useState(false);
  const [text, setText] = useState("");
  const [previous] = useState<Photos>(() => amend ? cache.get(view.day, meal) : []);
  const [photos, setPhotos] = useState<Photos>(previous);
  const [selection, setSelection] = useState<Selection>();
  const [thread, setThread] = useState<Exchange[]>([]);
  const [restrictions, setRestrictions] = useState({ queryOnly: false, noWeb: false });
  const { justAsk, disabled } = analysisPolicy({ text, conversation: thread, ...restrictions });
  const [response, setResponse] = useState<Extract<Proposal, { kind: "clarify" | "answer" }>>();
  const answer = useRef<HTMLDivElement>(null);
  useEffect(() => { if (response) answer.current?.scrollIntoView({ block: "start" }); }, [response]);
  // Retry the same proposal after a write failure, without submitting photos twice.
  type PendingAction = Extract<Action, { kind: "save" | "remember" }>;
  const pending = useRef<{ action: PendingAction; roles: ImageRole[] } | null>(null);
  const day = view.day;
  const mode = trial ? "trial" : amend ? "amend" : "record";

  function reset() { pending.current = null; setSelection(undefined); resetError(); }
  function clearThread() {
    reset(); setThread([]); setResponse(undefined); setText(""); setPhotos([]);
    setRestrictions({ queryOnly: false, noWeb: false });
  }
  function changeText(next: string) { setText(next); reset(); }
  function choose(entry: Entry) {
    if (!selection) return;
    run(() => save({ kind: "save", day, meal: entry.meal, status: "recorded",
      changes: [{ entryId: entry.id, food: nextAmount(entry, selection.amount) }] }));
  }
  async function saveProposal(action: PendingAction, roles: ImageRole[]) {
    pending.current = { action, roles };
    await save(action);
    pending.current = null;
    if (action.kind === "save" && action.status === "recorded" && roles.length) {
      const before = beforePhotos(photos, roles);
      if (before.length || roles.includes("after")) cache.remember(day, action.meal, before);
    }
  }
  async function submit() {
    if (pending.current) return saveProposal(pending.current.action, pending.current.roles);
    reset();
    const { meal: chosen, proposal, roles = [] } = await api.analyze({
      day, meal, mode, text, ...(thread.length ? { conversation: thread, ...restrictions } : {}),
    }, photos);
    switch (proposal.kind) {
      case "answer":
      case "clarify": {
        setResponse(proposal);
        if (view.analysisEnabled) {
          const reply = proposal.kind === "answer" ? proposal.text : proposal.question;
          setRestrictions({ queryOnly: justAsk || proposal.kind === "answer", noWeb: disabled });
          setThread(previous => [...previous, { input: text, reply }].slice(-3));
          setText("");
          setMeal(chosen);
        }
        return;
      }
      case "select": setSelection(proposal); return;
      case "view": return settle(proposal.day);
      case "skip": return save({ kind: "skip", meal: proposal.meal, day, skipped: true });
      case "remember": return saveProposal(proposal, roles);
      case "confirm": return save(proposal);
      case "save": return saveProposal({ ...proposal, day, meal: chosen }, roles);
    }
  }

  return <div className="stack">
    <div className="spread">
      <span className="muted">{shortDate(day)} · 北京时间</span>
      {!amend && <label className="check"><input type="checkbox" checked={trial} onChange={event => { setTrial(event.target.checked); reset(); }} />只试算</label>}
    </div>
    {amend ? <p>补记{mealName(meal)} · 将参考这餐已入账的食物。</p> : <MealPicker value={meal} onChange={value => { setMeal(value); reset(); }} />}
    <div className="tabs">
      <button aria-pressed={!manual} onClick={() => { setManual(false); reset(); }}><Sparkles size={16} />{view.analysisEnabled ? "智能记录" : "快捷记录"}</button>
      <button aria-pressed={manual} onClick={() => { setManual(true); reset(); }}><PenLine size={16} />手动录入</button>
    </div>
    {manual ? <FoodEditor submit={food => run(() => save({ kind: "save", day, meal, status: trial ? "trial" : "recorded",
      changes: [{ entryId: null, food }] }))} buttonText={trial ? "保存试算" : amend ? "添加到这餐" : "保存记录"} />
      : <form className="stack" onSubmit={event => { event.preventDefault(); run(submit); }}>
        {response && <div className="agent-answer" role="status" ref={answer}>
          <div className="spread">
            <strong>{response.kind === "answer" ? "查询结果 · 未入账" : "还需确认 · 未入账"}</strong>
            <button className="link" type="button" onClick={clearThread}>重新开始</button>
          </div>
          {thread.at(-1)?.input && <p className="muted">{thread.at(-1)?.input}</p>}
          <p>{response.kind === "answer" ? response.text : response.question}</p>
          <ResearchNote research={response.research} />
        </div>}
        <textarea aria-label="记录内容" rows={3} maxLength={2000} value={text} onChange={event => changeText(event.target.value)}
          placeholder={thread.length
            ? justAsk ? "继续查证，或说「帮我记下」并补充份量…" : "接着补充份量、回答问题或继续查证…"
            : amend ? "补充这餐吃了多少，也可以添加剩余食物的照片…"
            : "吃了什么？米饭建议注明份量，\n比如「约 100 克」或「半碗」。"} />
        {!thread.length && <div className="chips">
          {view.analysisEnabled && <button type="button" onClick={() => { if (!justAsk) changeText("只查不记，" + text); }}>只查不记</button>}
          {(amend ? ["米饭改成105g", "我又吃了100g米饭"] : ["米饭100g", "大杯美式", "一瓶白水"]).map(example =>
            <button type="button" key={example} onClick={() => changeText(example)}>{example}</button>)}
        </div>}
        <PhotoPicker previous={previous} enabled={view.analysisEnabled} provider={view.analysisProvider} photos={photos} run={run} change={next => { setPhotos(next); reset(); }} />
        {selection && <div className="question stack"><p>{selection.question}</p>
          {view.entries.filter(item => selection.entryIds.includes(item.id)).map((item, i) =>
            <button type="button" className="secondary" key={item.id} onClick={() => choose(item)}>
              {i + 1}. {mealName(item.meal)} · {item.name} {amountText(item)} → {selection.amount} {item.unit}
            </button>)}</div>}
        <button className="primary" disabled={busy || !!selection || (!text.trim() && !photos.length)}>
          {trial ? <Calculator size={19} /> : <Check size={19} />}{busy ? "正在分析…" : justAsk ? "查询" : thread.length ? "继续" : trial ? "保存试算" : amend ? "更新这餐" : "记入账本"}
        </button>
      </form>}
  </div>;
}
