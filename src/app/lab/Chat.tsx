"use client";
import { Letter, type LetterData } from "./Letter";
import { useTaskActions } from "./useTaskActions";
import { useConversation } from "./useConversation";
import { ProposalCard } from "./ProposalCard";
import { TaskError, type DraftSpec, type TaskDisplay } from "@/client/task-api";
import { Feedback } from "./AccountOptions";
import { ConversationFeedback } from "./ConversationFeedback";
import { Sheet } from "@/components/ui";
import { Composer } from "./Composer";
import { usePhotoIntake, type Photo } from "./usePhotoIntake";
import { PhotoPlacement } from "./PhotoPlacement";
import { EditChoices } from "./EditChoices";
import { receiptMove, dayCommand, dayIntent, dayShortcuts, mealName, type DayChange, type Transfer } from "@/lib/day-chat";
import { ChatPhotos } from "./ChatPhotos";
import { PhotoReviewDecision } from "./PhotoReviewDecision";
import { DuplicateReview } from "./DuplicateReview";
import { checkMeal, DuplicateWarning } from "@/lib/meal-duplicates";
import { DraftEditor } from "./DraftEditor";
import { FoodEditor } from "./FoodEditor";
import { useDraftHistory, visibleDraft, type Snapshot } from "./useDraftHistory";
import { GoalBars } from "@/components/journal/GoalBars";
import { TodayMeals } from "./TodayMeals";
import { HelpDialog } from "./HelpDialog";
import {quickQuestions} from "@/lib/meal-assist";
import { requestRecognition, recognitionError } from "@/client/recognition-response";
import type {Product,Measure} from "@/lib/journal";
import { scoopHabit, type ScoopContext } from "@/lib/scoop-habit";
import { normalized, matches } from "@/lib/food-library";
import { dishSample, dishCandidates, fixedProducts } from "@/lib/dishes";
import { applyMealLabels } from "@/lib/meal-label";
import { planTurn, routeEvent } from "@/client/turn-routing";
import { requestId } from "@/client/request-id";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ChevronDown, X, Search, LoaderCircle } from "lucide-react";
import { providerLabel, voiceLabels, type SiteServices } from "@/lib/site-model";
import type { JournalApi } from "@/lib/contracts";
import {
  editUnits,
  singleResize,
  offsetDay,
  meals,
  type Meal,
  type Food,
  type LedgerView,
} from "@/lib/journal";

import {
  fast,
  recorded,
  total,
  resize,
  plain,
  inferMeal,
  statedMeal,
  draftMealCorrection,

  metricFood,
  reconcile,
} from "@/lib/lab";
import { dateAnswer, draftDate, localDay, mealDate, mentionsMeals } from "@/lib/meal-date";
import { useLocalDay } from "@/client/use-local-day";
import "./lab.css";
import "./editable-draft.css";

import { feedbackDraft, missingPhotoFood, selectedPhotoTurn, replyText, contextLimit, editDraft, snapshot, mergeTurns, type Turn } from "@/lib/chat-window";

export default function Chat({
  api,
  active,
  hosted,
  services,
  canConfigure,
}: {
  services: SiteServices;
  canConfigure?: boolean;
  api: JournalApi;
  active: boolean;
  hosted: boolean;
}) {
  const voice = voiceLabels(services);
  // A proposal belongs to its original conversation, even across midnight.
  const calendarDay = useLocalDay();
  const [today, setWindowDay] = useState(calendarDay);
  const historical = today !== calendarDay;
  const [review, setReview] = useState<{ warning: DuplicateWarning; command: string; day: string }>();
  const [recentUpdate, setRecentUpdate] = useState("");
  useEffect(() => {
    if (!recentUpdate) return;
    const timer = window.setTimeout(() => setRecentUpdate(""), 8000);
    return () => window.clearTimeout(timer);
  }, [recentUpdate]);
  const [openDay, setOpenDay] = useState("");
  const detailsOpen = active && !historical && openDay === today;
  const [feedback, setFeedback] = useState<{body:string; fromChat:boolean}>();
  const [sendingFeedback, setSendingFeedback] = useState(false);
  const [selectedPhoto, selectPhoto] = useState<string>();
  const [reviewRequest, setReviewRequest] = useState<{ id: string; question: string }>();
  const [draftDay, setDraftDay] = useState("");


  const [focused, setFocused] = useState(false);
  const editor = useRef<HTMLTextAreaElement>(null);
  const dock = useRef<HTMLFieldSetElement>(null);
  const [view, setView] = useState<LedgerView>(),
    [prior, setPrior] = useState<LedgerView>();
  const [ledgerRetry, retryLedger] = useState(0);
  const [ledgerFailed, setLedgerFailed] = useState(false);
  const [meal, setMeal] = useState<Meal>("lunch");
  const {history,setTurns,loaded,retry:reconnect,connectionError}=useConversation({hosted,active,day:today,
    async load({letter,resume,runtime}){
      setLetter(letter);
      setRecovered(runtime?.kinds.includes("meal")?undefined:resume);
      await tasks.connect(runtime);
      if(view?.day===today && !busy)void api.read(today,true).then(next=>{if(next.day===today)setView(current=>current?.day===today?next:current)}).catch(()=>{});
    },
  });
  const [letter, setLetter] = useState<LetterData>();
  const turns = history.filter(t => t.day === today);
  const [folded, setFolded] = useState(false);
  const [draftWindow, setDraftWindow] = useState(today);
  const [pending, setDraft] = useState<Food[]>([]), [text, setText] = useState("");
  const [task, setBusy] = useState(""), [error, setError] = useState("");
  const [voicing,setVoicing]=useState(false);
  // The lab entry point has no account prop. Fall back to the ledger's
  // declared capability only when the session did not specify a provider.
  const provider = services.modelProvider !== undefined
    ? services.modelProvider
    : view?.analysisEnabled ? view.analysisProvider : null;
  const photoEnabled = provider !== null;
  const linkedPhoto = photoEnabled ? selectedPhotoTurn(turns, today, selectedPhoto) : undefined;
  useEffect(() => {
    if (!photoEnabled || !active || historical) selectPhoto(undefined);
    if (historical || !active || !linkedPhoto || linkedPhoto.id !== reviewRequest?.id || text.trim() !== reviewRequest?.question)
      setReviewRequest(undefined);
  }, [active, historical, photoEnabled, linkedPhoto, reviewRequest, text]);
  const intake = usePhotoIntake({
    day: calendarDay, enabled: photoEnabled, error: setError,
    ready: active && !historical && view?.day === today && !!loaded && !task && !voicing && !feedback,
    selected: () => { selectPhoto(undefined); setOpenDay(""); editor.current?.blur(); },
    recognize: () => {
      if (feedbackDraft(text.trim()) !== undefined || editingRow || review) return;
      void send("", { automatic: true });
    },
  });
  const { photos, add, clear: clearPhotos, compressing } = intake;
  const [localPhoto, setLocalPhoto] = useState(false);
  const [parked, setParked] = useState<Snapshot[]>([]);
  const draft = draftWindow === today ? pending : [];
  const [offers,setOffers]=useState<Product[]>([]);
  const [measure,setMeasure]=useState<Measure>();
  const priorMeasure=view?.measures?.find(m=>normalized(m.name)===normalized(measure?.name??""));
  const suggestion = !photos.length ? offers[0] ?? (!draft.length ? view?.suggestions?.[0] : undefined) : undefined;
  const rules=[...(view?.measures??[]).map(m=>m.name+"每"+m.scoops+"勺是"+m.grams+"克"),...(view?.habits??[]).filter(h=>!view?.measures?.some(m=>h.startsWith(m.name+"每")))];
  const busy = compressing ? "正在压缩照片，可继续输入" : task;
  const [habitOffer,setHabitOffer]=useState<string>();
  useEffect(()=>{setOffers([]);setMeasure(undefined);declined.current.clear();setParked([]);setLocalPhoto(false)},[today]);
  const scoop=useRef<ScoopContext|undefined>(undefined);
  const [choices,setChoices]=useState<Map<string,string>>(new Map());
  const candidates=draft.length ? dishCandidates(view?.dishes??[],draft,view?.products??[]) : [];
  const declined=useRef(new Set<string>());
  const [question,setQuestion]=useState<{title:string;options:string[]}>();
  const [inFlight,setInFlight]=useState("");
  const queued=useRef<string[]>([]);
  const queuedDay=useRef("");
  const [queuedCount,setQueuedCount]=useState(0);
  const [elapsed, setElapsed] = useState(0);
  const [pendingEdit, setPendingEdit] = useState<{change:DayChange; reply:string}>();
  const [transfer, setTransfer] = useState<Transfer & {day:string; wording?:string}>();
  const [recovered, setRecovered] = useState<{change:DayChange; reply:string; turnId:string}>();
  const edit = pendingEdit?.change.day === today ? pendingEdit :
    recovered && recovered.change.day === today && !draft.length && turns.at(-1)?.id === recovered.turnId
      ? recovered : undefined;
  const sample = useRef<{epoch:string;text:string;corrections?:string[];manualEdits?:string[];hasImages:boolean;corrected:boolean;usedModel:boolean} | undefined>(undefined);
  const [editingRow, setEditingRow] = useState<{ index: number; base: Food[]; window: string; lookup: boolean }>();
  const [removed, setRemoved] = useState<{ draft: Snapshot; window: string }>();
  const draftSpec:DraftSpec|undefined=draft.length?{
    day:draftDay,meal,foods:draft,
    choices:candidates.flatMap(({name}) => {
      const matches = draft.filter(x => normalized(x.name) === normalized(name));
      const choice = choices.get(name);
      if (choice === "fix" && (matches.length !== 1 || !dishSample(matches[0]))) return [];
      return choice ? [{name, fix: choice === "fix"}] : [];
    }),
    sample:sample.current?.epoch===view?.contributionEpoch?sample.current:undefined,
  }:undefined;
  const timeline = useDraftHistory(today, draftSpec);
  function mergeDisplay(data:TaskDisplay){
    const turn=data.exchange;
    if(turn && turn.day===today)setTurns(t=>mergeTurns(t,[turn],turn.day));
  }
  const tasks=useTaskActions({day:today,active,busy:!!busy,draft:draftSpec,progress:setBusy,error:setError,
    editing:()=>editingRow?.window===today || !!dock.current?.querySelector(".ticket input:focus"),
    saved:mergeDisplay,
    restore(d){
      setPendingEdit(undefined);setTransfer(undefined);setRecovered(undefined);
      const savedDraft=d?.heldDraft??(d?.operation==="save"?d:undefined);
      if(savedDraft?.foods?.length){
        change(savedDraft.foods, true, d?.originalDraft);
        setDraftDay(savedDraft.day??"");setMeal(savedDraft.meal??"lunch");
        setQuestion(d?.question);
        setChoices(new Map(savedDraft.choices?.map(c=>[c.name,c.fix?"fix":"name"])));
        sample.current=undefined;
      }else change([]);
    }});
  const working = !!busy || voicing || !!queuedCount || tasks.syncing || !!editingRow || !!review;
  const canLeave = !working && !parked.length && (!draft.length || tasks.draftSynced);
  const holding = !canLeave || !!draft.length || !!tasks.activeEdit || !!tasks.others.length;
  useEffect(() => {
    if (!historical) return;
    setOpenDay("");
    setFocused(false);
    if (loaded && !holding) setWindowDay(calendarDay);
  }, [historical, calendarDay, loaded, holding]);
  function openWindow(day: string) {
    if (!canLeave) return;
    change([]);
    setError("");
    setOpenDay("");
    setWindowDay(day);
  }
  async function commitTask(command="",acknowledge=""){
    if(busy||queuedCount)return;
    setBusy("更新账本");setError("");setElapsed(0);
    try{
      const receipt=await tasks.confirm(command||undefined,acknowledge);
      api.invalidate?.(receipt.affectedDays??[today]);
      if (today !== localDay()) {
        const days = receipt.affectedDays?.length ? receipt.affectedDays : [draftDay || today];
        setRecentUpdate("已更新 " + days.join("、") + " 的账本");
      }
      if(command)setText("");
      setPendingEdit(undefined);setTransfer(undefined);setRecovered(undefined);
      change([]);
      const day=today;
      const refresh=await Promise.allSettled([api.read(day,true),api.read(offsetDay(day,-1),true)]);
      if(refresh[0].status==="fulfilled")setView(refresh[0].value);
      else setError("已经记入。今日合计未能刷新，请重新打开查看。");
      if(refresh[1].status==="fulfilled")setPrior(refresh[1].value);
    }catch(e){
      if(e instanceof DuplicateWarning){
        setReview({warning:e,command,day:draftDay});return;
      }
      if(e instanceof TaskError && ["resource_changed","stale_task","stale_proposal","presentation_required","focus_changed"].includes(e.code??"")){
        setView(await api.read(today,true).catch(()=>view));
        await tasks.reload().catch(()=>{});
      }
      setError((e as Error).message);
    }finally{setBusy("")}
  }
  async function discardTask(raw="取消修改",typed=false){
    if(busy)return;
    setBusy("正在取消");
    try{
      await tasks.discard();
      if(typed)setText("");
      change([]);setHabitOffer(undefined);setError("");
      append(raw,"已取消，账本未变。");
    }catch(e){setError((e as Error).message)}
    finally{setBusy("")}
  }
  const stop = useRef<AbortController | null>(null),
    id = useRef(""),
    list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!active) return;
    let stale = false;
    setHabitOffer(undefined);
    setLedgerFailed(false);
    const day = today;
    if (!draft.length) setMeal(inferMeal("", [], new Date().getHours()));
    api
      .read(day,true)
      .then((v) => {
        if (!stale) setView(v);
      })
      .catch(() => { if (!stale) setLedgerFailed(true); });
    api
      .read(offsetDay(day, -1))
      .then((v) => {
        if (!stale) setPrior(v);
      })
      .catch(() => {});
    return () => {
      stale = true;
    };
  }, [active, today, ledgerRetry]);
  useEffect(() => {
    list.current?.scrollTo({ top: list.current.scrollHeight });
  }, [history, busy, error, draft.length, suggestion?.id, folded, tasks.selected?.version]);
  useEffect(() => {
    if (!busy) return;
    const start = Date.now();
    const timer = setInterval(
      () => setElapsed(Math.floor((Date.now() - start) / 1000)),
      500,
    );
    return () => clearInterval(timer);
  }, [!!busy]);
  const localImages = useRef(new Map<string, string[]>());
  useEffect(() => {
    const batches = localImages.current;
    return () => {
      batches.forEach(urls => urls.forEach(url => URL.revokeObjectURL(url)));
      batches.clear();
    };
  }, [today]);
  function append(ask: string, answer: string, items?: Food[], sent?: {id?:string; files:Photo[]; photoText?:string}) {
    const turn={id:sent?.id ?? requestId(),day:today,ask,answer,photoText:sent?.photoText,snapshot:items?.length?snapshot(items):undefined};
    if (sent?.files.length && !sent.id) {
      localImages.current.set(turn.id,sent.files.map(p => URL.createObjectURL(p.file)));
      if (hosted) setError("照片未同步，仅在当前页面可查看。");
    }
    const visible = sent?.files.length ? {...turn,photoCount:sent.files.length} : turn;
    setTurns(t=>mergeTurns(t,[visible],today));
    if(hosted) void fetch("/api/chat-day",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(turn),keepalive:true})
      .then(r=>{if(!r.ok) throw Error();})
      .catch(()=>setError("本轮对话未同步，账本状态请以今日目标为准。"));
  }
  function change(items: Food[], initial = false, origin?: Snapshot, replay = false) {
    setEditingRow(undefined);
    setRemoved(undefined);
    if (initial || !items.length) timeline.begin(origin);
    else if (!replay) timeline.remember();
    if (!items.length || initial) setChoices(new Map());
    if (!items.length) {sample.current = undefined;scoop.current=undefined;setLocalPhoto(false);}
    else if (!initial && sample.current) sample.current.corrected = true;
    setReview(undefined);
    id.current = requestId();
    setFolded(false);
    setDraftWindow(today);
    if (!items.length) setQuestion(undefined);
    setDraft(items);
    if (!items.length) setDraftDay("");
  }
  function replayDraft(next?: Snapshot) {
    if (!next) return;
    change(next.foods, false, undefined, true);
    setChoices(new Map(next.choices.map(c => [c.name, c.fix ? "fix" : "name"])));
    setDraftDay(next.day);
    setMeal(next.meal);
    setQuestion(undefined);
    setError("");
    sample.current?.manualEdits?.push("恢复草稿");
  }
  function openFood(index: number, lookup = false) {
    setOpenDay("");
    setEditingRow({ index, base: pending, window: today, lookup });
  }
  async function editFoods(foods: Food[], note: string) {
    if (busy || queuedCount || (today !== localDay() && !draft.length && !editingRow)) return;
    if (!foods.length) {
      if (tasks.managing) {
        setBusy("移除最后一项");
        try { await tasks.discard(); }
        catch (e) { setError((e as Error).message); return; }
        finally { setBusy(""); }
      }
      change([]);
      if (draftSpec) setRemoved({ draft: visibleDraft(draftSpec), window: today });
      return;
    }
    if (!draft.length) setDraftDay(today);
    sample.current?.manualEdits?.push(note);
    setError("");
    setQuestion(undefined);
    change(foods, !draft.length);
  }
  function abandon() {
    if (tasks.managing) { void discardTask("放弃草稿"); return; }
    change([]);
    setHabitOffer(undefined);
    append("放弃草稿", "已清空草稿，账本未变。");
    setError("");
  }
  function reassignDraft(selected: Meal) {
    if (groups.length > 1) {
      setError("草稿包含多餐，请在菜名上方分别选择餐次。");
      return false;
    }
    setMeal(selected);
    change(draft.map(f => f.mealHint ? { ...f, mealHint: selected } : f));
    return true;
  }
  function chooseDay(day:string, raw?:string) {
    timeline.remember();
    setDraftDay(day);
    setFolded(false);
    setReview(undefined);
    setError("");
    id.current = requestId();
    if (sample.current) {
      sample.current.corrected = true;
      if (raw) sample.current.corrections?.push(raw);
      else sample.current.manualEdits?.push("选择日期 "+day);
    }
    if (raw) {
      setText("");
      append(raw,"已选 "+day+"，请核对草稿后确认记入。");
    }
  }
  async function answerMeasure(accept:boolean){
    if(!measure || busy)return;
    if(!accept){setMeasure(undefined);return;}
    setBusy("更新换算");
    try{
      setView(await api.write(localDay(),{kind:"measure",value:measure,previous:priorMeasure,remove:false,requestId:requestId()}));
      setMeasure(undefined);
      append("保存换算",measure.name+"已保存勺重换算，可在营养库修改。");
    }catch(e){setError((e as Error).message)}finally{setBusy("")}
  }
  async function answerHabit(accept:boolean){
    if(!habitOffer||busy)return;
    if(!accept){declined.current.add(habitOffer);setHabitOffer(undefined);return;}
    setBusy("保存饮食习惯");
    try{
      setView(await api.write(localDay(),{kind:"habit",text:habitOffer,remove:false,requestId:requestId()}));
      setHabitOffer(undefined);
      append("记住这个习惯","已记住「"+habitOffer+"」，可在「食品库 → 习惯表」里修改或移除。");
    }catch(e){setError((e as Error).message);}
    finally{setBusy("");}
  }
  async function answerSuggestion(accept: boolean, reply?: string) {
    if (!suggestion || busy) return;
    setBusy("更新食品库");
    setElapsed(0);
    setError("");
    try {
      if(offers.length){
        if(accept)setView(await api.write(localDay(),{kind:"acceptReference",product:suggestion,official:suggestion.official,requestId:requestId()}));
        else declined.current.add("label:"+normalized(suggestion.name));
        setOffers(all=>all.slice(1));
      }else{
      const updated = await api.write(localDay(), {
        kind: "answerSuggestion", requestId: requestId(), entryId: suggestion.id, accept,
      });
      setView(updated);
      }
      if (reply) setText("");
      append(reply ?? (accept ? "加入营养库" : "不用"), accept
        ? "已将" + suggestion.name + "加入营养库。"
        : "没有把" + suggestion.name + "加入营养库，记餐不受影响。");
    } catch (e) {
      setError((e as Error).message);
    } finally { setBusy(""); }
  }
  async function applyEdit(raw: string, typed = false) {
    if (!edit || busy || edit.change.day !== localDay()) return;
    setBusy("更新账本");
    setError("");
    try {
      const next = await api.write(today, edit.change);
      setRecovered(undefined);
      setView(next);
      if (typed) setText("");
      setPendingEdit(undefined);
      setTransfer(undefined);
      const op = edit.change.revision;
      if ("edits" in op) void api.read(offsetDay(today,-1),true).then(setPrior).catch(()=>{});
      const message = "edits" in op ? "已确认 "+op.edits.length+" 项修改" : op.op === "replace" ? "已替换为"+op.food.name+" "+op.food.amount+op.food.unit :
        op.op === "move" ? "已移至" + mealName(op.meal) :
        "amount" in op ? "已改为 " + op.amount + editUnits[op.op] : "已删除 " + edit.change.entryIds.length + " 项";
      append(raw, message + "，今日已记 " + total(recorded(next)) + " kcal。");
    } catch (e) {
      setError((e as Error).message);
      if ((e as {status?:number}).status === 409) {
        setPendingEdit(undefined);
        setTransfer(undefined);
        setRecovered(undefined);
        setView(await api.read(today,true).catch(() => view));
      }
    } finally { setBusy(""); }
  }
  function submitText(){
    if (voicing || compressing) return;
    if (today !== localDay()) { setError("日期已切换，输入已保留，请先核对日期。"); return; }
    const raw=text.trim();
    if(busy && stop.current && raw){
      if(queued.current.join("，").length+raw.length>=800){setError("本轮补充太长，请稍后继续。");return;}
      // Match a normal send. If the user starts typing again the editor
      // regains focus, otherwise the finished draft opens in full.
      editor.current?.blur();
      queuedDay.current=today;
      queued.current.push(raw);setQueuedCount(queued.current.length);setText("");return;
    }
    if (raw && !busy && linkedPhoto?.id && !photos.length) {
      const action = planTurn(raw, tasks, draft, view?.entries ?? []);
      if (action.confirm || action.cancel) {
        setError("这次正在引用照片。要确认或放弃草稿，请先取消引用原图。");
        return;
      }
      editor.current?.blur();
      setReviewRequest({ id: linkedPhoto.id, question: raw });
      return;
    }
    void send(raw);
  }
  useEffect(()=>{
    if(busy||!queuedCount||!queued.current.length||!active)return;
    const extra=queued.current.splice(0);
    setQueuedCount(0);
    if(queuedDay.current!==localDay()){
      setText(t=>[...extra,t].filter(Boolean).join("，"));
      setError("日期已切换，补充内容已放回输入框，请核对日期。");
      return;
    }
    void send(extra.join("，"), { extras: extra });
  },[busy,queuedCount,active]);
  async function send(raw: string, options: {
    shortcut?: boolean; extras?: string[]; automatic?: boolean; reviewId?: string;
  } = {}) {
    const { shortcut, extras, automatic, reviewId: lookup } = options;
    const now = new Date();
    const current = localDay(now);
    if (current !== today) {
      setError("日期已切换，输入已保留，请先核对日期。");
      return;
    }
    if (lookup && (lookup !== linkedPhoto?.id || !hosted || photos.length)) return;
    if (voicing || !view || !loaded || busy || (!raw && !photos.length)) return;
    if (photos.length && !photoEnabled) return;
    if (photos.length) intake.pause();
    const photoDraft = !!photos.length && !raw;
    const plan = planTurn(raw, tasks, draft, view.entries);
    const { routed, contextual, consult, summaryRequest, copyRequest } = plan;
    if(routed)routeEvent("input");
    if (tasks.managing && !photos.length) {
      const exact = plan.confirm;
      if(extras && exact){setError("请先核对刚刚生成的内容，再点确认。");return}
      if (tasks.selected && plan.cancel && draft.length && routed &&
          !/^(?:放弃|清空)草稿[。！!]*$/.test(raw) && tasks.selected.status !== "waiting_input") {
        setText("");
        setError("已保留草稿。如需清空，请点「放弃草稿」。");
        return;
      }
      if(tasks.selected && plan.cancel && !(draft.length && routed && tasks.selected.status === "waiting_input")){
        if(routed)routeEvent("cancel");
        return discardTask(raw,true);
      }
      if(tasks.activeEdit && exact)return commitTask(raw);
      if(tasks.selected?.result.display?.operation==="save" && draft.length && exact){
        if(!draftDay){setError("请先选择用餐日期。");return;}
        return commitTask(raw);
      }
      if(!tasks.selected && tasks.others.length && exact){
        setText("");setError("请在待处理列表中选中要确认的那一项。");return;
      }
    }
    if(extras && /^(?:确认|确定|保存|好|好的|记上|记下|记下来|加入|要|确认入账|确认移动|确认修改|确认删除)[。！!]*$/.test(raw)){
      setError("请先核对刚刚生成的内容，再点确认。");
      return;
    }
    const report = !shortcut ? feedbackDraft(raw) : undefined;
    if (report !== undefined) {
      editor.current?.blur();
      setFeedback({body:report,fromChat:true});
      return;
    }
    setOpenDay("");
    if(!extras && !automatic) {editor.current?.blur();setFocused(false);}
    if (!photos.length && /^(?:撤销|撤回|回退)(?:上一步|上一笔|刚才的记录)?[。！!]*$/.test(raw)) {
      setText("");
      setError("");
      append(raw, draft.length ? "可以直接修改或放弃待确认草稿。已入账的菜品请展开「今日目标」修改或删除。" : "请展开「今日目标」，找到要修改或删除的菜品。");
      return;
    }
    if (edit && !photos.length) {
      const revision = edit.change.revision;
      const singleAmount = singleResize(revision);
      const confirmAmount = !extras && singleAmount &&
        /^(?:确认|确定)[，, ]*直接改(?:吧|了)?[。！!]*$/.test(raw.trim());
      if (confirmAmount || /^(确认|确定|确认修改|确认删除|确认移动)[。！!]*$/.test(raw)) {
        const op = edit.change.revision.op;
        if ((raw.startsWith("确认删除") && op !== "delete") || (raw.startsWith("确认移动") && op !== "move")) {
          setError("当前待确认的操作不同，请核对下方按钮。");
          return;
        }
        return applyEdit(raw,true);
      }
      if (/^(取消|不用了?|不需要|不要了?|算了|不改了|取消修改)[。！!]*$/.test(raw)) {
        setPendingEdit(undefined);
        setTransfer(undefined);
        setText("");
        setError("");
        append(raw,"已取消，账本未变。");
        return;
      }
    }
    if(!edit && measure && !photos.length && /^(保存换算|不用|不保存|要|好|不要)[。！!]*$/.test(raw)){
      setText("");return answerMeasure(/^(保存换算|要|好)/.test(raw));
    }
    if(!edit && !measure && habitOffer && !photos.length && /^(?:记住习惯|记住这个习惯|暂不记住|别记住)[。！!]*$/.test(raw)){
      setText("");
      return answerHabit(raw.startsWith("记住"));
    }
    if (!edit && !measure && !habitOffer && suggestion && /^(?:要|好|好的|可以|是|加入营养库|加入|加到食品库|加入食品库|要加入|要加入食品库|存入食品库)[。！!]*$/.test(raw))
      return answerSuggestion(true, raw);
    if (!edit && !measure && !habitOffer && suggestion && /^(?:不|否|不要|不用|不加|不用了|不要了|不加入|不了|暂不|算了|跳过)[。！!]*$/.test(raw))
      return answerSuggestion(false, raw);
    // This hint only preserves a fraction during date parsing. The server
    // checks the preceding turn's private bill data independently.
    const shareReply = !photos.length && !draft.length && turns.at(-1)?.answer.includes("按计入菜品合计约")
      && /^(?:那|再|还是|这次|我|就|只|按|改成|换成|改为|算作|吃了|算我|占|整单|总量|的|比例|大约|约)*\d+\/\d+(?:[~〜至到-]\d+\/\d+)?(?:呢|吧|算|来算|重算|估算|算一下|左右|再算一次)*$/u.test(raw.normalize("NFKC").replace(/[\s,。!?]/g,""));
    let parsed;
    let multipleDays = false;
    try {
      parsed = shareReply || copyRequest || summaryRequest || plan.planning
        ? { day: undefined, text: raw } : mealDate(raw, current);
    }
    catch (e) {
      const message = (e as Error).message;
      if (!message.includes("按日期分开") || (!routed && !/移|挪|改|删除|换|转到/.test(raw))) {
        if (routed) routeEvent("date_blocked");
        setError(message);
        return;
      }
      // Preserve the whole transfer request for server-side date and row checks.
      multipleDays = routed;
      parsed = { day: today, text: raw };
    }

    const pendingOrder=!photos.length && !draft.length && turns.at(-1)?.answer.includes("订单菜品（未入账）");
    const boundReceipts = tasks.managing && tasks.features.includes("continuity");
    let moveReceipt: string | undefined;
    if (!photos.length && parsed.day && dateAnswer(raw) && !pendingOrder) {
      if (draft.length) {
        const explicitMeal = raw.match(/早餐|早饭|午餐|午饭|晚餐|晚饭|加餐|夜宵|宵夜/);
        const assigned = explicitMeal && statedMeal(explicitMeal[0]);
        if (assigned && !reassignDraft(assigned)) return;
        chooseDay(parsed.day,raw);
        return;
      }
      if(boundReceipts && !tasks.selected && !lookup && parsed.day < today && /这|刚|上一|上顿|那|它|吃的|喝的|改|移|挪/.test(raw)){
        moveReceipt=turns.at(-1)?.id;
      }
      const receipt = boundReceipts ? undefined : [...turns].reverse().find(t=>t.answer.startsWith("已记入 "))?.answer;
      if (receipt?.startsWith("已记入 "+today+" ") && parsed.day < today && /这|刚|上一|上顿|那|它|吃的|喝的|改|移|挪/.test(raw)) {
        setBusy("核对用餐日期");
        setError("");
        try {
          const [source,target] = await Promise.all([api.read(today,true),api.read(parsed.day,true)]);
          if (today !== localDay()) throw Error("日期已切换，请重新发送。");
          const answer = receiptMove(source,target,receipt,raw,requestId());
          setView(source);
          setTransfer(undefined);
          if(tasks.managing&&answer.change){await tasks.edit(answer.change,raw);setText("");return;}
          setPendingEdit(answer.change ? {change:answer.change,reply:answer.reply} : undefined);
          setText("");
          append(raw,answer.change ? "拟修改 · "+answer.reply : answer.reply);
        } catch(e) { setError(recognitionError(e)); }
        finally { setBusy(""); }
        return;
      }
    }
    const lastTransfer = transfer?.day === today ? transfer : undefined;
    const intent = shortcut && dayShortcuts.some(q=>q===raw) ? "read" : !photos.length && (!parsed.day || parsed.day === today)
      ? dayIntent(raw, !!draft.length, lastTransfer) : undefined;
    // Only bypass the contextual model for a deterministic local command.
    const compound = multipleDays || (raw.match(/改为|改成|改到|移到|挪到|删除|删掉|换成|移至|转到/g)?.length??0)>1 || /昨天|前天|上周|[0-9]+[月日号]/.test(raw);
    const local = intent && !compound && dayCommand(raw,view,id.current,lastTransfer);
    if (!lookup && intent && local && plan.localCommand &&
        (intent === "read" ? plan.localRead : local.change || local.transfer)) {
      setBusy("核对今日账本");
      setError("");
      try {
        const fresh = await api.read(today, true);
        setView(fresh);
        const answer=dayCommand(raw,fresh,requestId(),lastTransfer);
        if (today !== localDay()) throw Error("日期已切换，请重新发送。");
        if(answer) {
          if (intent === "edit") {
            if(routed)routeEvent("shortcut");
            const wording = fresh.shareWording ? raw : undefined;
            const correctionText = wording ? [...(lastTransfer?.wording ? [lastTransfer.wording] : []), wording] : undefined;
            setTransfer(answer.transfer ? {...answer.transfer,day:today,wording} : undefined);
            if(tasks.managing&&answer.change){
              await tasks.edit({...answer.change,correctionText},raw);setText("");return;
            }
            setPendingEdit(answer.change ? {change:{...answer.change,correctionText},reply:answer.reply} : undefined);
          }
          if(intent==="read" && tasks.selected)await tasks.park();
          if (!shortcut) setText("");
          append(raw,answer.change ? "拟修改 · " + answer.reply : answer.reply);
          return;
        }
      } catch(e) { setError(recognitionError(e)); return; }
      finally { setBusy(""); }
    }
    const completePhoto = !photos.length && missingPhotoFood(turns.at(-1)) &&
      /^(?:好|好的|要记|记|记上|记下|都记|一起记|补齐图中食物)[。！!]*$/.test(raw);
    const followUp = contextual || shareReply || completePhoto || !!lookup || !!pendingOrder || !!extras || compound || summaryRequest || copyRequest || !!edit || !!tasks.activeEdit || intent==="edit" || /换|改|其实|说错|刚才|上一|那份|那个|这个|它|少算|多算|只吃|只喝|不是|不对|一半|剩下|第[一二三四五六七八九1-9]/.test(raw);
    const input = parsed.text.replace(/^(?:改成|改为|记到|记入|算作|这是|这顿是|是)(?=早饭|早餐|午餐|午饭|晚餐|晚饭|夜宵|加餐|早上|晚上|上午|下午|中午|凌晨|\d{1,2}(?:点|时|:))/, "");
    const hour = now.getHours();
    const correction = !photos.length && draft.length ? draftMealCorrection(input) : undefined;
    const timing = correction ?? statedMeal(raw) ?? statedMeal(input);
    const timeOnly = /^(?:上午|下午|晚上|凌晨|早上|中午|(?:上午|下午|晚上|凌晨|早上|中午)?(?:[01]?\d|2[0-3])(?:点|时|:\d\d))$/.test(input);
    const multi = mentionsMeals(raw) || (!photoDraft && draft.some(f => f.mealHint));
    const newMeal = photoDraft || (!consult && draft.length > 0 && (
      /^(?:另记|新的一餐|下一顿吃了|重新记一餐|换一餐|(?:请|帮我|先|麻烦)*(?:另开|另起)一[餐顿])/.test(input) ||
      (!followUp && !multi && timing && timing !== meal && /^(?:早饭|早餐|午餐|午饭|晚餐|晚饭|加餐|夜宵)[ ,:]*[^ ,:。!]/.test(input)
        && !/改成|改为|其实是|这顿是|记到|换成/.test(raw))
    ));
    const base = newMeal ? [] : draft;
    const chosenDay = draftDate(current,hour,parsed.day,base.length ? draftDay : undefined);
    const day = chosenDay || current;
    const selected = timing ?? (base.length && !timeOnly ? meal : inferMeal(input, [], hour));
    if (!pendingOrder && !photos.length && !draft.length && parsed.day && !input) {
      setError("请把日期和食物一起发来，例如「昨天午餐一碗米饭」。");
      return;
    }
    if (
      !photos.length &&
      draft.length &&
      !completePhoto && /^(记上|记下|记下来|确认|确认入账|保存|好|好的)[。！!]?$/.test(raw)
    ) {
      await save(raw, chosenDay);
      return;
    }
    if (!photos.length && draft.length && (
      (parsed.day && /^(?:改成|改为|记到|记入|是|这是|算|算作|补记|的|[。! ])*$/.test(input)) ||
      timeOnly || correction
    )) {
      if ((correction || timeOnly || timing) && !reassignDraft(selected)) return;
      setFolded(false);
      if (sample.current) {
        sample.current.corrected = true;
        sample.current.corrections?.push(raw);
      }

      if (!correction && !timeOnly && !timing) timeline.remember();
      setDraftDay(chosenDay);
      id.current = requestId();
      setText("");
      setError("");
      append(raw, chosenDay ? "已改为 " + chosenDay + " " + mealName(selected) + "，还没入账。" : "已更新餐次，请选择用餐日期。");
      return;
    }
    setError("");
    setElapsed(0);
    setBusy("匹配食物");
    const ask = [photos.length ? photos.length + " 张照片" : "", raw]
      .filter(Boolean)
      .join(" · ");
    const sent: {id?:string; files:Photo[]; photoText?:string} = {files:photos};
    let processing=false;
    let serverDisplay:TaskDisplay|undefined;
    try {
      const query = /^(吃了多少|热量汇总|总热量|吃了什么|多少大卡)[?]?$/.test(input);
      const planMeal = !query && !consult && !followUp && !photos.length && !base.length && !multi && tasks.selected?.status!=="waiting_input";
      const likelyList = /[,，、+和]|还有|以及|另外|再加/.test(input) ||
        (input.match(/(?:[零一二两三四五六七八九十半]|\d+(?:\.\d+)?)\s*(?:份|盒|瓶|杯|勺|碗|袋|个|根|块|片|包|罐|克|毫升|ml|g)/gi)?.length ?? 0) > 1;
      const target = query && day !== view.day ? await api.read(day) : view;
      let offer:string|undefined;
      const conversion=!edit && !extras && !multi && !consult && !query && !photos.length && base.length===1 &&
        /^(?:吃了|喝了|是|每)?[0-9.]+勺(?:(?:是|=)?[0-9.]+(?:克|g))?(?:啊|呀)?(?:[，,。!！](?:请|麻烦|好好|再|仔细)*(?:看图|看清|看仔细)?(?:行不行|好吗)?)?$/i.test(raw.trim()) ? scoopHabit(raw,base,rules,scoop.current) : undefined;
      const draftEdit = lookup || contextual || multipleDays ? undefined : conversion?.food ? [conversion.food] : !extras && intent!=="edit" && !edit && !multi && !consult && !photos.length && !query ? editDraft(input, base) : undefined;
      let clear = draftEdit?.length === 0;
      const half = draftEdit ?? (!followUp && !multi && !consult && !photos.length && !query && resize(input, base));
      let result = half
        ? { foods: half, reply: clear ? "已清空草稿，账本未变。" : "已更新草稿" }
        : !(planMeal && (likelyList || (tasks.features.includes("portions") &&
            /盒|勺|瓶|杯|包|袋|罐/.test(raw)))) && !followUp && !multi && !photos.length && (!consult || query) &&
            (!base.length || query) && (!query || plan.localRead)
          ? await fast(input, selected, target, prior)
          : undefined;
      if (!result) {
        if (!followUp && !multi && !consult && base.length && !photos.length && /^(再加|加上|还有)/.test(raw)) {
          const extra = await fast(
            raw.replace(/^(再加|加上|还有)/, ""),
            selected,
            view,
            prior,
          );
          if (extra?.foods.length)
            result = {
              foods: [...base, ...extra.foods],
              reply: "已补充 · " + extra.reply,
            };
        }
      }
      const usedModel = !result;
      if (!result) {
        processing=true;
        setQuestion(undefined);
        setInFlight(ask||"照片");
        if(!extras&&!shortcut&&!automatic)setText("");
        setBusy(photos.length || lookup ? "正在看图" : consult ? "正在分析饮食" : "正在估算");
        const form = new FormData();
        form.set("text", completePhoto
          ? "补齐上一张照片解析中遗漏的同餐食物，按可食量目测估算，保留已有草稿，不重复添加已入账项。"
          : raw);
        if (lookup) {
          form.set("retryPhotoTurn", lookup);
          form.set("photoReviewConfirmed", lookup);
        }
        if (planMeal) form.set("planMeal","1");
        form.set("perItemMeals", "1");
        form.set("day", day);
        if (!lookup && view.contributionEpoch && (!base.length || sample.current?.epoch === view.contributionEpoch))
          form.set("epoch", view.contributionEpoch);
        form.set("draft", JSON.stringify(base));
        form.set("interactive","1");
        form.set("localTime",now.toTimeString().slice(0,5));
        if(edit && !newMeal) form.set("pendingEdit",edit.reply);
        form.set("windowDay", current);
        if (base.length && draftDay) {
          form.set("draftDay", draftDay);
          form.set("draftMeal", meal);
        }
        if (newMeal) form.set("newMeal", "1");
        if (multipleDays) form.set("multipleDays", "1");
        // Include unsynced exchanges too, including the previous response during a slow write.
        if(!newMeal && (!tasks.managing||!tasks.features.some(f=>f==="continuity"||f==="evidence"))){
          const recent=turns.slice(-120);
          while(JSON.stringify(recent).length>contextLimit) recent.shift();
          form.set("recent",JSON.stringify(recent));
        }
        if (hosted && photos.length) form.set("chatPhotos","1");
        photos.forEach((p) => form.append("photo", p.file));
        const controller = new AbortController();
        stop.current = controller;
        if(tasks.managing){
          form.set("ask",raw);form.set("selectedMeal",selected);form.set("targetDay",chosenDay);
          if(moveReceipt)form.set("moveReceipt",moveReceipt);
          if(consult)form.set(plan.consultField,"1");
          serverDisplay=await tasks.run(form,!!newMeal||(!routed&&consult),controller.signal,setBusy);
        }
        const data = serverDisplay ?? await requestRecognition("/api/lab", form, controller.signal, planMeal ? 95000 : multi ? 78000 : lookup ? 74000 : 55000, stage => setBusy(stage === "mealPlan" ? "正在拆分食物" : stage === "meal" ? "正在估算" : stage));
        // TaskApi already verified this response's account and conversation.
        // A pending preview stays in that window. Do not replay a legacy mutation.
        if (controller.signal.aborted || (!serverDisplay && today !== localDay()))
          throw Error("已停止或日期已切换");
        if(serverDisplay) {
          mergeDisplay(serverDisplay);
          if(serverDisplay.preserveTask || serverDisplay.heldDraft){
            clearPhotos();selectPhoto(undefined);
            return;
          }
          if(serverDisplay.operation==="edit"){
            setPendingEdit(undefined);setTransfer(undefined);setRecovered(undefined);
            change([]);clearPhotos();selectPhoto(undefined);
            return;
          }
          if(!routed&&consult&&draft.length)change([]);
        }
        sent.id = data.photoTurn;
        sent.photoText = data.photoText;
        if (lookup) selectPhoto(undefined);
        offer=data.habit;
        const products=view.products??[];
        const pending:Product[]=data.offers??[];
        if(pending.length)setOffers(prev=>{
          const fresh=pending.filter(p=>!matches(products,p.name).length && !declined.current.has("label:"+normalized(p.name)));
          return [...fresh,...prev.filter(p=>!matches(fresh,p.name).length)];
        });
        setQuestion(data.action==="update"?data.question:undefined);
        if (data.change && !consult && data.change.day===today && today===localDay()) {
          const correctionText=view.shareWording ? [...(edit?.change.correctionText??[]),raw] : undefined;
          setPendingEdit({change:{...data.change,correctionText},reply:data.reply});
          setTransfer(undefined);
          setFolded(true);
          append(ask,"拟修改 · "+data.reply,undefined,sent);
          clearPhotos();
          return;
        }
        if (!Array.isArray(data.foods) || typeof data.reply !== "string")
          throw Error("识别结果不完整，请重试");
        if (multi && data.foods.some((f: Food) => !f.mealHint))
          throw Error("部分菜品没有餐次，请刷新页面后重试");
        clear = data.action === "clear" && !consult && base.length > 0;
        const recognized = plain(data.foods);
        const { foods, matched } = await reconcile(
          recognized,
          [...products,...fixedProducts(view.dishes,products)],
          base,
        );
        result = {
          foods: foods.map((f,i) => ({ ...f, traceId: recognized[i].traceId, mealHint: recognized[i].mealHint })),
          reply: matched ? data.reply + " 已沿用匹配的营养数据。" : data.reply,
        };
      }
      if (result.foods.length > 20) throw Error("请分两次添加");
      let next: Food[] | undefined;
      if(clear || result.foods.length) {setPendingEdit(undefined);setTransfer(undefined);}
      if (photoDraft && !tasks.managing) {
        if (draftSpec) setParked(items => [visibleDraft(draftSpec), ...items]);
        setLocalPhoto(true);
      }
      if (clear || (photoDraft && !result.foods.length)) change([]);
      else if (result.foods.length) {
        const chosenMeal = serverDisplay?.meal ?? timing ??
            (base.length || /昨天/.test(input)
              ? selected
              : inferMeal(input, result.foods, hour));
        setMeal(chosenMeal);
        // Only describe the draft. The confirmation button owns the meal assignment.
        result.reply = result.reply.replace(/^(?:已将|已为你将)?(?:早餐|午餐|晚餐|加餐)?(?:已)?记(?:了|入了?)(?:早餐|午餐|晚餐|加餐)?[：:，、 ]*/, "待确认 · ");
        setDraftDay(serverDisplay?.day??chosenDay);
        next = applyMealLabels(raw, result.foods.map(metricFood), view.products ?? [])
          .map((f,i) => ({ ...f, traceId: result.foods[i].traceId, mealHint: result.foods[i].mealHint }));
        if (!base.length) {
          sample.current = !lookup && view.contributionEpoch && raw.length<=800 ? {
            ...(view.shareWording ? {corrections:[], manualEdits:[]} : {}),
            epoch:view.contributionEpoch, text:raw, hasImages:!!photos.length, corrected:false, usedModel,
          } : undefined;
        } else if (sample.current) {
          if (raw) sample.current.corrections?.push(...(extras??[raw]));
          sample.current.hasImages ||= !!photos.length;
          sample.current.usedModel ||= usedModel;
        }
        const portion=!consult ? scoopHabit(raw,next,rules,base.length?scoop.current:undefined) : undefined;
        scoop.current=portion?.context;
        if(portion?.food){
          next=[portion.food];
          result.reply=portion.food.note;
        }
        if(portion?.offer)setMeasure(portion.context.ratio);
        else if(!base.length || (measure && !next.some(f=>f.name===measure.name)))setMeasure(undefined);
        change(next, !base.length, serverDisplay?.originalDraft);
      } else if (draft.length) {
        setFolded(true);
      }
      if(offer && !declined.current.has(offer))setHabitOffer(offer);
      else if(!base.length || clear || next || /不要记住|不记住|别记住|不保存/.test(raw))setHabitOffer(undefined);
      if(!serverDisplay && tasks.managing && next?.length){
        const local=await tasks.sync({day:chosenDay,meal:timing??(base.length||/昨天/.test(input)?selected:inferMeal(input,next,hour)),
          foods:next,choices:[],sample:sample.current},ask,!!newMeal);
        if(local.result.display)mergeDisplay(local.result.display);
      }else if(!serverDisplay) {
        if(clear&&tasks.managing)await tasks.discard();
        if(query&&tasks.selected)await tasks.park();
        append(ask, query ? day + " · " + result.reply.replace("今天还没有", "还没有") : result.reply, next, sent);
      }
      if(!processing&&!extras&&!shortcut)setText("");
      clearPhotos();
    } catch (e) {
      const extra=queued.current.splice(0);
      setQueuedCount(0);
      if((processing||extras) && (raw || extra.length))setText(t=>[raw,...extra,t].filter(Boolean).join("，"));
      setError(stop.current?.signal.aborted
        ? "已停止，输入已保留。"
        : recognitionError(e) + "。输入已保留，尚未入账。");
    } finally {
      setInFlight("");
      stop.current = null;
      setBusy("");
    }
  }
  async function save(command = "", day = draftDay, duplicateCheck = "") {
    if (!view || busy) return;
    if (!draft.length) return;
    if (!day || !draftDay) {
      setFolded(false);
      if (command) setText("");
      setError("请先选择这餐是昨天还是今天吃的。");
      return;
    }
    if(tasks.managing)return commitTask(command,duplicateCheck);
    setBusy("更新账本");
    setElapsed(0);
    setError("");
    try {
      const updated = await api.write(
        day,
        {
          kind: "save",
          handledReferences:true,
          dishChoices:draftSpec?.choices ?? [],
          contribution: sample.current?.epoch === view.contributionEpoch ? sample.current : undefined,
          day,
          meal,
          requestId: id.current,
          duplicateCheck,
          status: "recorded",
          changes: draft.map((food) => ({ food, entryId: null })),
        },
      );
      const current = localDay();
      if (day === current) setView(updated);
      else { setView(v => v && ({ ...v, products: updated.products, suggestions: updated.suggestions }));
        void api.read(current).then(setView).catch(() => setError("今日合计刷新失败，请重新打开主页。"));
      }
      if (day === offsetDay(current, -1)) setPrior(updated);
      if (command) setText("");
      append(
        command,
        "已记入 " + day + " " +
              groups.map(g => g.label + " · " + g.items.map(f => f.name).join("、")).join("；") +
              " · " +
              total(draft) +
              " kcal",
        draft,
      );
      change([]);
    } catch (e) {
      if (e instanceof DuplicateWarning) {
        setReview({warning: e, command, day});
        return;
      }
      setError((e as Error).message + " 请重试或刷新核对。");
    } finally {
      setBusy("");
    }
  }
  useEffect(() => {
    if (!active) {
      setOpenDay("");
      setFocused(false);
      return;
    }
    const viewport = window.visualViewport;
    const home = dock.current?.closest<HTMLElement>(".bite");
    if (!home || !viewport) return;
    let motion: Animation | undefined;
    const composer = dock.current?.querySelector(".composer");
    let layers: Animation[] = [];
    function stopMotion() {
      motion?.cancel();
      motion = undefined;
      layers.forEach(layer => layer.cancel());
      layers = [];
      home?.classList.remove("keyboard-closing", "gliding");
    }
    const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");
    let height = viewport.height;
    let top = viewport.offsetTop;
    let lastChange = -Infinity;
    // In standalone iOS both viewport heights can shrink together.
    let restingHeight = window.innerHeight;
    let restingWidth = window.innerWidth;
    let settling = 0;
    function afterBlur() {
      clearTimeout(settling);
      settling = window.setTimeout(() => {
        settling = 0;
        resize();
      }, 350);
    }
    const notice = dock.current?.querySelector<HTMLElement>(":scope > small");
    function applyViewport() {
      if (!home) return;
      const covered = Math.max(0, Math.max(restingHeight, window.innerHeight) - height);
      const keyboard = covered > 80;
      if (keyboard && !home.classList.contains("keyboard") && notice) {
        const space = notice.offsetHeight + parseFloat(getComputedStyle(notice).marginTop);
        home.style.setProperty("--notice-height", space + "px");
      }
      home.style.setProperty("--covered", covered + "px");
      home.style.height = height + "px";
      home.style.top = top + "px";
      home.classList.toggle("keyboard", keyboard);
    }
    function resize() {
      if (!viewport || !home || viewport.scale !== 1) return;
      const rotated = restingWidth !== window.innerWidth;
      const editing = settling || home.querySelector("textarea:focus, input:focus");
      if (rotated || !editing) {
        restingWidth = window.innerWidth;
        restingHeight = window.innerHeight;
      }
      // WebKit can publish the final keyboard geometry before the native pan
      // has started. Interpolate a single jump, follow continuous updates directly.
      const jump = Math.max(Math.abs(height - viewport.height), Math.abs(top - viewport.offsetTop));
      if (!jump && !rotated) {
        // A blur may reset the resting height without another viewport event.
        if (!editing && home.classList.contains("keyboard")) applyViewport();
        return;
      }
      const now = performance.now();
      const animate = !!editing && !rotated && jump > 140 && now - lastChange >= 80 && !reduceMotion.matches;
      lastChange = now;
      const from = animate && composer ? composer.getBoundingClientRect().bottom : null;
      const fromTop = animate ? home.getBoundingClientRect().top : 0;
      // For the unscrolled welcome screen, move independent layers rather
      // than resizing the full layout for every keyboard animation frame.
      const keyboardChanged = home.classList.contains("keyboard") !==
        (Math.max(restingHeight, window.innerHeight) - viewport.height > 80);
      const intro = animate && keyboardChanged && Math.min(height, viewport.height) >= 420 &&
        !home.querySelector(".ticket, .thumbs, .today-panel:not([inert])") &&
        !editor.current?.value && !stream?.scrollTop ? stream?.querySelector(".intro h1") : null;
      const introTop = intro?.getBoundingClientRect().top;
      stopMotion();
      if (intro) home.classList.add("gliding");
      height = viewport.height;
      top = viewport.offsetTop;
      applyViewport();
      if (from === null || !composer) return;

      // Measure the two dock positions once. The browser interpolates the
      // available height; no JS frame loop or repeated footer measurement.
      const shift = fromTop - top;
      const delta = from - composer.getBoundingClientRect().bottom - shift;
      if (delta < 0 && !home.classList.contains("keyboard")) home.classList.add("keyboard-closing");
      const timing = { duration: 240, easing: delta > 0 ? "cubic-bezier(.2,.75,.25,1)" : "ease-in-out" };
      const translate = (el: Element, y: number) => el.animate([
        { transform: "translateY(" + y + "px)" }, { transform: "translateY(0)" },
      ], timing);
      if (intro && introTop != null && stream && dock.current) {
        const offset = introTop - intro.getBoundingClientRect().top - shift;
        layers = [translate(dock.current, delta), translate(stream, offset)];
        motion = translate(home, shift);
      } else {
        motion = home.animate([
          { height: height + delta + "px", transform: "translateY(" + shift + "px)" },
          { height: height + "px", transform: "translateY(0)" },
        ], timing);
      }
      motion.onfinish = () => {
        stopMotion();
        followLatest();
      };
    }
    function outside(event: PointerEvent) {
      if (!dock.current?.contains(event.target as Node)) {
        if (document.activeElement === editor.current) editor.current?.blur();
      }
    }
    // Give a short empty screen a little spring without scrolling the document.
    const stream = list.current;
    let startY: number | undefined;
    function startDrag(e: TouchEvent) {
      if (
        !stream ||
        stream.scrollHeight > stream.clientHeight ||
        e.touches.length !== 1 ||
        !stream.querySelector(".intro")
      )
        return;
      startY = e.touches[0].clientY;
      stream.style.transition = "none";
    }
    function moveDrag(e: TouchEvent) {
      if (!stream || startY === undefined || e.touches.length !== 1) return;
      const dy = e.touches[0].clientY - startY;
      stream.style.transform = "translateY(" + 24 * Math.tanh(dy / 120) + "px)";
    }
    function endDrag() {
      startY = undefined;
      if (!stream) return;
      stream.style.transition = "transform 240ms ease-out";
      stream.style.transform = "";
    }
    stream?.addEventListener("touchstart", startDrag, { passive: true });
    stream?.addEventListener("touchmove", moveDrag, { passive: true });
    stream?.addEventListener("touchend", endDrag);
    stream?.addEventListener("touchcancel", endDrag);
    // Follow the latest message through keyboard and composer resizes, unless reading above.
    let pinned = true;
    let lastStreamHeight = stream?.clientHeight;
    function trackScroll() {
      // A resize can fire scroll before ResizeObserver delivers the new size.
      if (!motion && stream && stream.clientHeight === lastStreamHeight)
        pinned = stream.scrollHeight - stream.scrollTop - stream.clientHeight < 12;
    }
    function followLatest() {
      if (!stream || stream.firstElementChild?.classList.contains("intro")) return;
      lastStreamHeight = stream.clientHeight;
      if (pinned) stream.scrollTop = stream.scrollHeight;
    }
    const follow = new ResizeObserver(followLatest);
    if (stream) {
      trackScroll();
      stream.addEventListener("scroll", trackScroll);
      follow.observe(stream);
    }
    applyViewport();
    home.addEventListener("focusout", afterBlur);
    window.addEventListener("resize", resize);
    viewport.addEventListener("resize", resize);
    viewport.addEventListener("scroll", resize);
    document.addEventListener("pointerdown", outside);
    return () => {
      stopMotion();
      clearTimeout(settling);
      home.removeEventListener("focusout", afterBlur);
      window.removeEventListener("resize", resize);
      follow.disconnect();
      stream?.removeEventListener("scroll", trackScroll);
      home.classList.remove("keyboard", "keyboard-closing");
      endDrag();
      stream?.removeEventListener("touchstart", startDrag);
      stream?.removeEventListener("touchmove", moveDrag);
      stream?.removeEventListener("touchend", endDrag);
      stream?.removeEventListener("touchcancel", endDrag);
      viewport.removeEventListener("resize", resize);
      viewport.removeEventListener("scroll", resize);
      document.removeEventListener("pointerdown", outside);
    };
  }, [active]);
  function fitEditor() {
    const el = editor.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = !el.value && draft.length && !focused ? "30px" : Math.min(116, el.scrollHeight) + "px";
  }
  useLayoutEffect(fitEditor, [text, focused, active, compressing, photos.length, voicing, draft.length]);
  const expanded =
    focused || compressing || (voicing && !!text) || photos.length > 0 || text.includes("\n") || text.length > 12;
  const groups = meals.map(m => ({ ...m, items: draft.filter(f => (f.mealHint ?? meal) === m.id) }))
    .filter(g => g.items.length);
  const matchingView = draftDay === view?.day ? view : draftDay === prior?.day ? prior : undefined;
  const duplicates = draft.length ? checkMeal(matchingView?.entries ?? [], draftDay, meal,
    draft.map(food => ({ food, entryId: null }))) : [];
  return (
    <>
    {active && reviewRequest && linkedPhoto?.id === reviewRequest.id &&
      <PhotoReviewDecision turn={linkedPhoto} question={reviewRequest.question}
        close={() => setReviewRequest(undefined)}
        submit={includePhoto => {
          setReviewRequest(undefined);
          selectPhoto(undefined);
          void send(reviewRequest.question, { reviewId: includePhoto ? reviewRequest.id : undefined });
        }} />}
    {active && feedback !== undefined &&
      <Sheet title="意见反馈" busy={sendingFeedback} error="" close={() => setFeedback(undefined)}>
        <Feedback initialText={feedback.body} initialImages={feedback.fromChat ? photos.map(p => p.file) : []}
          onBusy={setSendingFeedback}
          onSent={() => { if (feedback.fromChat) { setText(""); clearPhotos(); } }} />
      </Sheet>}
    {active && view && editingRow?.window === today && editingRow.base === pending && !busy &&
      <FoodEditor initial={draft[editingRow.index]} lookup={editingRow.lookup} meal={meal} view={view}
        close={() => setEditingRow(undefined)} apply={food => {
          const i = editingRow.index;
          const next = i < 0 ? [...draft, food] : draft.map((f, j) => i === j ? food : f);
          void editFoods(next, (i < 0 ? "添加" : "编辑") + food.name);
        }} />}
    {active && review && draft.length > 0 &&
      <DuplicateReview day={review.day} meal={meal} warning={review.warning}
        close={() => { setReview(undefined); setFolded(false); if (review.command) setText(""); }}
        confirm={() => {
          setReview(undefined);
          void save(review.command, review.day, review.warning.token);
        }}
        remove={() => {
          const skip = new Set(review.warning.pairs.map(pair => pair.index));
          const remaining = draft.filter((_, i) => !skip.has(i));
          draft.forEach((food,i)=>{if(skip.has(i)) sample.current?.manualEdits?.push("移除"+food.name);});
          void editFoods(remaining, "移除疑似重复项");
          if (review.command) setText("");
          append("移除疑似重复项", remaining.length ? "其他菜品仍待确认。" : "已清空草稿，原记录未改动。", remaining);
        }} />}
    <div
      className="bite"
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault();
        if (!busy && view && e.dataTransfer.files.length)
          void add(Array.from(e.dataTransfer.files));
      }}
    >
      <header>
        <img src="/art/mark.svg" alt="" width="36" />
        <b>食迹</b>
        {!hosted && <span>对话测试版</span>}
        <HelpDialog />
        {!historical && (hosted ? <ConversationFeedback key={today} day={today} turns={turns}
          disabled={!loaded || !!busy || voicing || sendingFeedback} /> :
          <button type="button" className="chat-feedback" aria-haspopup="dialog" disabled={!!busy}
            onClick={() => setFeedback({body:"",fromChat:false})}>反馈</button>)}
      </header>
      {historical ? <div className="review-window">
        <span role="status">正在核对 {today} 的餐次</span>
        <button type="button" className="secondary compact"
          disabled={!canLeave}
          onClick={() => openWindow(calendarDay)}>进入今天</button>
      </div> : <section className="today-bar">
        <button className="today-toggle" aria-expanded={detailsOpen} aria-controls="today-breakdown"
          disabled={!!busy || view?.day !== today} onClick={() => setOpenDay(detailsOpen ? "" : today)}>
          <span className="goal-heading">
            今日目标
            {!detailsOpen && <GoalBars view={view} compact />}
            <ChevronDown size={16} />
          </span>
          <span className="goal-clip" aria-hidden={!detailsOpen}><GoalBars view={view} /></span>
        </button>
      </section>}
      <div className="today-panel" id="today-breakdown" inert={!detailsOpen}>
        {active && !historical && view?.day === today &&
          <TodayMeals api={api} view={view}
          update={(next, message) => {
            setView(next);
            setPendingEdit(undefined);
            setTransfer(undefined);
            append("", message + "，今日已记 " + total(recorded(next)) + " kcal。");
          }} />}
      </div>
      <div className="stream" ref={list} aria-live="polite">
        {!historical && !draft.length && !turns.length && !letter && !suggestion && !inFlight && (
          <div className="intro">
            <img src="/art/lunch.svg" alt="" width="124" />
            <h1>这顿吃了什么？</h1>
            {provider === null ? (
              <p>查热量和手动记餐无需密钥。{canConfigure && <>要用照片识别或对话，请先<a href="#account">配置我的模型</a>。</>}</p>
            ) : <p>拍张照，或说说吃了什么、吃了多少。</p>}
            <details><summary>常用问题</summary>
              {quickQuestions(view,prior).map(question => (
                <button key={question} disabled={!!busy || !view}
                  onClick={() => void send(question, { shortcut: true })}>
                  {question}
                </button>
              ))}
            </details>
          </div>
        )}
        {turns.map((t, i) => (
          <article key={t.id ?? i}>
            {t.ask && <p>
              {!!t.photoCount && <ChatPhotos turn={t} active={active} local={t.id ? localImages.current.get(t.id) : undefined} />}
              {t.photoCount ? <span className="photo-caption">{t.ask.replace(/^\d+ 张照片(?: · )?/, "")}</span> : t.ask}
            </p>}
            <div>{replyText(t.answer)}
              {!historical && i === turns.length - 1 && missingPhotoFood(t) &&
                <button type="button" className="secondary compact fill-photo" disabled={!!busy || !!photos.length || !!text}
                  onClick={() => void send("补齐图中食物")}>补齐图中食物</button>}
              {t.photoText && <details className="photo-reading">
                <summary>{t.photoCount ? "查看照片解析" : "查看原图复查结果"}</summary>
                <span>{t.photoText}</span>
              </details>}
              {!historical && !!t.photoCount && t.id && hosted && photoEnabled && !localImages.current.has(t.id) &&
                <button className="link photo-reference" type="button" disabled={!!busy || !!photos.length}
                  onClick={() => { selectPhoto(t.id); editor.current?.focus(); }}>引用原图追问</button>}
            </div>
          </article>
        ))}
        {letter && <Letter key={letter.id} data={letter} historySize={turns.length} />}
        {!tasks.managing && parked.length > 0 && <details className="waiting-tasks">
          <summary>本页另有 {parked.length} 份草稿</summary>
          {parked.map((d, i) => <button type="button" key={i} className="secondary compact" disabled={!!busy}
            onClick={() => {
              const rest = parked.filter(p => p !== d);
              setParked(draftSpec ? [visibleDraft(draftSpec), ...rest] : rest);
              sample.current = undefined;
              timeline.begin(d);
              replayDraft(d);
            }}>{d.foods.map(f => f.name).join("、")}</button>)}
        </details>}
        <ProposalCard display={tasks.activeEdit} pending={tasks.others} ready={tasks.ready} busy={!!busy||!!queuedCount||tasks.syncing}
          onConfirm={()=>void commitTask()} onCancel={()=>void discardTask()} onResume={tasks.resume}
          interrupted={tasks.selected?.status==="interrupted" || tasks.selected?.status==="conflict"}/>
        {!historical && <>
        {edit && !tasks.activeEdit && <aside className="library-question day-change">
          <b>{edit === recovered ? "上次没改成功 · " : "待确认 · "}{"edits" in edit.change.revision && edit.change.revision.edits.length > 1 ? "批量修改账本" : "修改今日账本"}</b>
          {turns.at(-1)?.answer !== "拟修改 · " + edit.reply && <p>{edit.reply}</p>}
          <div className="row">
            <button disabled={!!busy} className="secondary compact" onClick={() => {
              setPendingEdit(undefined); setTransfer(undefined); append("取消修改","账本未变。");
            }}>取消</button>
            <button disabled={!!busy || !!queuedCount} className={edit.change.revision.op==="delete" ? "danger compact" : "primary compact"}
              onClick={() => applyEdit("确认修改")}>{edit.change.revision.op==="delete" ? "确认删除" : "确认修改"}</button>
          </div>
        </aside>}
        {measure && !edit && !busy && !photos.length && !text && <aside className="library-question">
          <b>要为「{measure.name}」保存 {measure.scoops} 勺 = {measure.grams} 克吗？</b>
          <p>{priorMeasure ? "将替换原换算 "+priorMeasure.scoops+" 勺 = "+priorMeasure.grams+" 克。" : "仅用于这款食品，不加入习惯表。"}</p>
          <div className="row"><button className="secondary compact" onClick={()=>answerMeasure(false)}>不用</button>
          <button className="primary compact" onClick={()=>answerMeasure(true)}>保存换算</button></div>
        </aside>}
        {!measure && habitOffer && !edit && !busy && !photos.length && !text && <aside className="library-question">
          <b>要把「{habitOffer}」加入习惯表吗？</b>
          <p>只影响以后的估算，这餐的记录不变。</p>
          <div className="row">
            <button className="secondary compact" onClick={()=>answerHabit(false)}>暂不记住</button>
            <button className="primary compact" onClick={()=>answerHabit(true)}>记住习惯</button>
          </div>
        </aside>}
        {!edit && !measure && !habitOffer && !busy && !text && suggestion && (
          <aside className="library-question">
            <b>要把「{suggestion.name}」加入营养库吗？</b>
            <p>每 {suggestion.basis.amount} {suggestion.basis.unit}
              {suggestion.basis.nutrition.kcal !== null && " · " + suggestion.basis.nutrition.kcal + " kcal"}
              {suggestion.basis.nutrition.protein !== null && " · 蛋白质 " + suggestion.basis.nutrition.protein + " g"}
            </p>
            <div className="row">
              <button className="secondary compact" disabled={!!busy} onClick={() => answerSuggestion(false)}>不用</button>
              <button className="primary compact" disabled={!!busy} onClick={() => answerSuggestion(true)}>加入营养库</button>
            </div>
          </aside>
        )}
        {!!draft.length && question && !busy && !queuedCount && !text && !photos.length && <section className="clarify"><b>{question.title}</b><div className="quick-actions">
          {question.options.map(q=><button key={q} onClick={()=>void send("补充这餐："+q)}>{q}</button>)}</div></section>}
        {!busy && !queuedCount && !text && !photos.length && !voicing && !linkedPhoto &&
          <EditChoices task={tasks.selected} choose={answer => void send(answer)} />}
        </>}
        {recentUpdate && <p role="status">{recentUpdate}</p>}
        {inFlight&&<small className="sending">{queuedCount>0?"已收到 "+queuedCount+" 条补充 · ":""}{inFlight}</small>}
        {busy && (
          <p className="progress">
            <LoaderCircle size={16} />
            {busy} · {elapsed} 秒{" "}
            {stop.current && (
              <button onClick={() => stop.current?.abort()}>停止</button>
            )}
          </p>
        )}
        {connectionError && <p role="alert">当天对话还没同步，请先核对待办。 <button type="button" className="reconnect" onClick={reconnect}>重新连接</button></p>}
        {ledgerFailed && <p role="alert">账本连接失败。
          <button type="button" className="reconnect" onClick={() => retryLedger(n => n + 1)}>重新加载账本</button>
        </p>}
        {error && <p role="alert">{error}</p>}
        {tasks.failure && draftSpec && !busy && <aside className="library-question" role="alert">
          <p>{tasks.failure.message} 本页修改已保留，尚未记入。</p>
          <div className="row">{tasks.failure.conflict ? <>
            <button className="secondary compact" onClick={() => void tasks.recover("server")}>取回服务器版本</button>
            <button className="primary compact" onClick={() => void tasks.recover("copy")}>另存为新草稿</button>
          </> : <button className="secondary compact" onClick={() => void tasks.recover("retry")}>重试同步</button>}</div>
        </aside>}
      </div>
      <fieldset
        disabled={(!!task && !inFlight) || view?.day !== today || !loaded}
        ref={dock}
        className={expanded ? "dock expanded" : "dock"}
      >
        {draftSpec && !focused && !folded && !photos.length &&
          (tasks.selected?.result.display?.photoDraft || localPhoto) &&
          <PhotoPlacement key={tasks.selected?.taskId ?? "local"} pending={tasks.others}
            entries={[...recorded(view), ...recorded(prior)]} count={draft.length}
            duplicate={!!duplicates.length || !!tasks.selected?.result.display?.photoSeen}
            busy={!!busy || tasks.syncing || !!queuedCount}
            merge={tasks.merge} assign={(day, target) => {
              setDraftDay(day);
              setMeal(target);
              change(draft.map(f => f.mealHint ? { ...f, mealHint: target } : f));
            }} />}
        {draftSpec && <DraftEditor draft={draftSpec} today={today} historical={historical} duplicates={duplicates} candidates={candidates}
          busy={!!busy || !!queuedCount} ready={!tasks.managing || tasks.ready} folded={folded || focused}
          toggle={() => { editor.current?.blur(); setFolded(!(folded || focused)); }}
          undo={timeline.canUndo ? () => replayDraft(timeline.undo()) : undefined}
          reset={timeline.canReset ? () => replayDraft(timeline.reset()) : undefined}
          edit={openFood} update={editFoods} choice={(name, value) => {
            timeline.remember();
            setChoices(new Map(choices).set(name, value));
            id.current = requestId();
          }} date={chooseDay} assign={selected => {
            sample.current?.manualEdits?.push("整餐改为" + mealName(selected));
            reassignDraft(selected);
          }} discard={abandon} save={() => void save()} />}
        {!historical && <>
        {!draft.length && !edit && !tasks.activeEdit && !focused && !photos.length && !voicing && !inFlight &&
          <div className="food-shortcuts">
            {tasks.previousPending && <button type="button" disabled={!canLeave}
              onClick={() => openWindow(offsetDay(calendarDay, -1))}>查看昨日待办</button>}
            {removed?.window === today && <button type="button" onClick={() => replayDraft(removed.draft)}>撤销移除</button>}
            <button type="button" aria-haspopup="dialog" disabled={!!busy || !!queuedCount}
              onClick={() => openFood(-1)}><Search size={14} />查热量 · 手动记</button>
          </div>}
        {linkedPhoto && !photos.length && <button type="button" className="photo-linked" onClick={() => selectPhoto(undefined)}
          aria-label="取消引用原图">待选择是否复查 · {linkedPhoto.ask.slice(0, 26)} <X size={14} /></button>}
        {photoEnabled && !voicing && <div id="photo-notice" className="photo-notice">
          {photos.length ? <>
            <span role="status">{inFlight ? "正在识别照片，草稿待确认" :
              intake.paused ? "自动上传已暂停 · 可裁剪" : "即将上传识别 · 文字暂不发送"}</span>
            {!busy && (intake.paused ?
              <button type="button" onClick={() => void send("", { automatic: true })}>识别照片</button> :
              <button type="button" onClick={intake.pause}>暂停上传</button>)}
          </> : <>
            <span>{intake.cropFirst ? "选图后先在本机预览" : "选图自动上传识别 · 确认后入账"}</span>
            <button type="button" aria-pressed={intake.cropFirst} disabled={!!busy}
              onClick={() => intake.setCropFirst(!intake.cropFirst)}>
              {intake.cropFirst ? "恢复自动识别" : "先裁剪"}
            </button>
          </>}
        </div>}
        <Composer day={today} editor={editor} photos={photos} add={add}
          onCrop={intake.replace} onRemove={photo=>intake.replace(photo)}
          pausePhotos={intake.pause} photoEnabled={photoEnabled}
          text={text} setText={setText} submitText={submitText} setError={setError}
          voicing={voicing} setVoicing={setVoicing} voiceEnabled={active && !!view && !queuedCount && voice.length > 0}
          voiceHint={voice.length ? undefined : "本站未启用语音输入，请使用文字或照片"}
          focused={focused} setFocused={setFocused} closeDetails={()=>setOpenDay("")}
          busy={!!busy} compressing={compressing} inFlight={!!inFlight}
          hasDraft={!!draft.length} editing={!!edit||!!tasks.activeEdit} hasRecords={!!recorded(view).length}/>
        <small>
          {voicing ? "最长 60 秒 · 由 " + voice.join(" 或 ") + " 转写"
            : photos.length && hosted ? "照片随当天对话保留 24 小时"
            : provider === null ? "本站暂未启用模型识别"
            : `图文与相关记录由 ${providerLabel(provider)} 分析`}
        </small>
        </>}
      </fieldset>
    </div>
    </>
  );
}
