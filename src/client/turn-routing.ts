import type { Entry, Food } from "../lib/journal";
import { isNutritionQuestion } from "../lib/nutrition-chat";
import type { RuntimeTask } from "./task-api";

type Session = {
  managing: boolean;
  features: readonly string[];
  selected?: Pick<RuntimeTask, "status" | "result">;
};

const future = /明天|后天|明早|明晚|明夜|下周|下星期|下个月/;
const discussion = /怎么|如何|能否|可否|可以|合适|建议|推荐|思路|搭配|计划|打算|考虑|可能|要不要|想吃|想用|吃什么|选什么|好吗|行吗|会不会|想问|请问/;
const explicitLog = /帮我记|记一[笔下]|记入|记上|登记|记录|入账|补记|保存|改到|移到|删除/;

// A future date is a valid topic but never an eligible ledger destination.
export function futureDiscussion(raw: string) {
  return future.test(raw) && !explicitLog.test(raw) &&
    (discussion.test(raw) || isNutritionQuestion(raw.replace(/[?？]+$/, "")));
}

/** Decide which shortcuts to defer. Only the server can grant capabilities. */
export function planTurn(
  raw: string,
  { managing, features, selected }: Session,
  draft: readonly Pick<Food, "name">[],
  entries: readonly Pick<Entry, "name" | "status">[],
) {
  // A pending task can predate a rollout or rollback.
  const display = selected?.result.display;
  const routed = managing && (display ? display.routingVersion === 1 : features.includes("routing"));
  const summaryRequest = /饮食总结|总结今天|总结这周|周报|近七天/.test(raw);
  const copyRequest = /复制|照旧|老样子|同款|跟昨天一样/.test(raw);
  const nutritionRead = features.includes("nutrition") && /钠|纤维|蛋白质|碳水|脂肪|热量/.test(raw) &&
    /多少|为什么|怎么会|哪里|来源|来自|明细|分析|占比|超标/.test(raw) && !/改成|改为|帮我记|补记|换成|删掉/.test(raw);
  const planning = futureDiscussion(raw);
  const consult = planning || isNutritionQuestion(raw) || summaryRequest || nutritionRead;
  const confirm = /^(?:确认|确定|确认入账|确认记入|确认修改|确认移动|确认删除|(?:确认|确定)[，, ]*直接改(?:吧|了)?|好|好的|保存|记上|记下|记下来)[。！!]*$/.test(raw);
  const cancel = /^(取消|不用了?|不需要|不要了?|算了|不改了|取消修改|放弃草稿|清空草稿)[。！!]*$/.test(raw) ||
    (routed && /^(?:算了[，, ]*)?(?:别动了|不改了|取消这次修改)[。！!]*$/.test(raw));
  const ambiguousDraft = routed && !/草稿/.test(raw) && draft.some(food =>
    raw.includes(food.name) && entries.some(e => e.status === "recorded" && e.name === food.name),
  );
  const compound = /[，,；;。].+|同时|顺便|然后|再(?:告诉|算|看|问)|[“「『"]/.test(raw);
  const contextual = routed && (
    compound || planning ||
    selected?.status === "waiting_input" || display?.operation === "edit" || (!!selected && consult) ||
    /假如|要是|假设|如果|试算|先别|先不|别动|不要|不用|只想|只是想|单价|记住/.test(raw) || ambiguousDraft
  );
  return {
    routed, summaryRequest, copyRequest, consult, confirm, cancel, contextual, planning,
    consultField: routed ? "consultHint" : "consult",
    localRead: !routed || !selected,
    localCommand: !contextual && !(routed && consult),
  };
}

type Stage = "input" | "date_blocked" | "shortcut" | "fresh" | "continue" | "switch" | "presented" | "cancel";

/** Local diagnostics only. Never include text, arguments, accounts or task identifiers. */
export function routeEvent(stage: Stage) {
  if (typeof window !== "undefined") window.dispatchEvent(new CustomEvent("daybites:route", { detail: stage }));
}
