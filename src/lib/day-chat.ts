import { editUnits, meals, trackedFields, type Entry, type Food, type LedgerView, type Meal, type Revision, type Mutation } from "./journal";
import { dayProgress } from "./day-progress";
import { similarDish } from "./meal-duplicates";

export type DayChange = Extract<Mutation, {kind:"reviseDay"}>;
export type Transfer = {from: Meal; to: Meal};
export type DayAnswer = {reply: string; change?: DayChange; transfer?: Transfer};
export const mealName = (meal: Meal) => meals.find(m => m.id === meal)!.label;
const describe = (e: Food) => e.name + (e.amount == null ? "" : " " + e.amount + e.unit);
export const daySnapshot = (entries: Entry[]) => JSON.stringify(entries.map(e =>
  [e.id,e.meal,e.name,e.amount,e.unit,...trackedFields.map(({key})=>e.nutrition[key])]));

export function previewChange(day: string, entries: Entry[], selected: Entry[], revision: Revision, requestId: string): DayAnswer {
  if ("edits" in revision) return {reply:"请核对批量更改。"};
  if (revision.op === "move") selected = selected.filter(e => e.meal !== revision.meal);
  if (!selected.length) return {reply:"没有需要更改的记录。"};
  if ("amount" in revision && (selected.length !== 1 || selected[0].unit !== editUnits[revision.op] || !selected[0].amount))
    return {reply:"请按原记录的单位指定一项份量，克和毫升不能直接互换。"};
  if (revision.op==="replace" && selected.length!==1) return {reply:"你要替换哪一份？请告诉我餐次和菜名。"};
  const detail = meals.flatMap(({id,label}) => {
    const group = selected.filter(e => e.meal === id);
    return group.length ? [label + " · " + group.map(describe).join("、")] : [];
  }).join("；");
  const action = revision.op === "replace" ? "换成"+describe(revision.food)+(revision.food.nutrition.kcal==null?"":"（约 "+Math.round(revision.food.nutrition.kcal)+" kcal）") :
    revision.op === "delete" ? "删除" : "amount" in revision ? "改为 " + revision.amount + editUnits[revision.op] : "移至" + mealName(revision.meal);
  const duplicate = revision.op === "replace" ?
    entries.some(e=>e.id!==selected[0].id && e.meal===selected[0].meal && similarDish(e.name,revision.food.name)) :
    revision.op === "move" && selected.some((e,i) =>
    entries.some(other => other.meal === revision.meal && similarDish(other.name,e.name)) ||
    selected.slice(0,i).some(other => similarDish(other.name,e.name)));
  return { reply: detail + " → " + action + "。" + (duplicate ? "目标餐次有相似菜品，请核对是否重复。" : "") +
    (revision.op === "move" ? "全天摄入量不变。" : ""),
    change: {kind:"reviseDay", day, requestId, snapshot:daySnapshot(entries), entryIds:selected.map(e=>e.id), revision} };
}

function summary(view: LedgerView, entries: Entry[], meal?: Meal) {
  const foods = meal ? entries.filter(e=>e.meal===meal) : entries;
  const title = meal ? mealName(meal) : "今天";
  if (!foods.length) return title + "还没有已入账的记录。";
  const lines = meals.flatMap(({id,label})=>{
    const items = foods.filter(e=>e.meal===id);
    return items.length ? [label + " · " + items.map(describe).join("、")] : [];
  });
  const totals = dayProgress(foods,view.goals).map(r => r.label +
    (r.amount == null ? "未知" : r.amount + r.unit + (r.missing ? "（部分）":"")));
  return [...lines, title + "合计 " + totals.join("、")].join("\n");
}

const mealPattern = /早餐|午餐(?!肉)|晚餐|加餐/g;
function normalize(raw:string) {
  return raw.normalize("NFKC").replace(/[\s,。!]/g,"").replace(/早饭/g,"早餐").replace(/午饭/g,"午餐")
    .replace(/晚饭/g,"晚餐").replace(/夜宵/g,"加餐");
}
const mealId = (label:string) => meals.find(m=>m.label===label)!.id;
export const dayShortcuts = ["今天吃了多少？", "离目标还差多少？", "哪餐热量最高？"] as const;
const [, gapQuestion, mealQuestion] = dayShortcuts.map(shortcut);
function shortcut(raw: string) {
  return normalize(raw).replace(/^(今天|今日)/,"").replace(/\?+$/, "");
}

function goalGaps(view: LedgerView, entries: Entry[]) {
  return dayProgress(entries, view.goals).map(({key,label,amount,unit,goal,missing}) => {
    const target = key === "sodiumMg" ? "钠上限" : label;
    if (!goal) return target + "未设置";
    if (amount == null) return target + " · 摄入量未知";
    const delta = Math.round((goal - amount) * 100) / 100;
    const status = delta < 0 ? "超出 " + -delta + unit :
      delta === 0 ? (key === "sodiumMg" ? "已到上限" : "已达标") :
      (key === "sodiumMg" ? "距上限 " : "还差 ") + delta + unit;
    return target + " · " + status + (missing ? "（仅计已知值）" : "");
  }).join("\n");
}

function highestMeal(entries: Entry[]) {
  if (entries.some(e=>e.nutrition.kcal == null)) return "部分菜品缺少热量数据，暂时无法判断哪餐最高。";
  const totals = meals.map(({id,label}) => {
    const items = entries.filter(e=>e.meal===id);
    return {label, count:items.length, kcal:items.reduce((sum,e)=>sum+e.nutrition.kcal!,0)};
  }).filter(m=>m.count);
  const max = Math.max(...totals.map(m=>m.kcal));
  const names = totals.filter(m=>m.kcal===max).map(m=>m.label);
  return "今天已记录的餐次中，" + names.join("、") + (names.length>1 ? "并列最高，各 " : "热量最高，") +
    Math.round(max) + " kcal。\n" + totals.map(m=>m.label+" "+Math.round(m.kcal)+" kcal").join(" · ");
}
const query = /^(?:请|帮我|给我|让我|我想)?(?:查一下|查查|查询|看一下|看看|查看|看|显示|列出|总结一下|汇总)?(?:我|的|今天|今日|已记|入账|饮食|摄入|记录|所有|全部|餐食|营养|早餐|午餐|晚餐|加餐)*(?:数据|明细|账本|记录|吃了什么|吃了啥|吃了多少|吃了哪些|吃过什么|有哪些菜|吃了多少热量|热量汇总|总热量|多少大卡|营养汇总|营养素|营养成分)[呢吗?]*$/;
export function dayIntent(raw:string, draft:boolean, transfer?:Transfer) {
  const t=normalize(raw);
  if ([gapQuestion,mealQuestion].includes(shortcut(raw))) return "read";
  if (query.test(t) && !(draft && !/今天|今日|已记|账本|记录|午餐|早餐|晚餐|加餐/.test(t) && /营养素|营养成分/.test(t))) return "read";
  if (/草稿|如果|假设|假如|要是|别删|不要|不用|能不能|会怎样|[?]/.test(t)) return;
  if (transfer && /^(?:只有|除了|全部|都|剩下|其他|保留|只留|全选|其余)/.test(t)) return "edit";
  if (draft && !/已记|已入账|账本|记错|算错|算到|记到.*里/.test(t)) return;
  if (/去掉.*(?:皮|骨|酱|糖|油)/.test(t) && !/已记|账本|已入账/.test(t)) return;
  if (/删|移到|移至|移去|挪到|转到|改到|改成|改为|改下|归到|记错|算错|分错|只留|保留.+其余|调到|清空|换到|调成|改一下|改回|改至|剔除|去掉/.test(t) ||
    /(?:早餐|午餐|晚餐|加餐).*(?:算到|记到|算在|记在|是|放到|归到).*(?:早餐|午餐|晚餐|加餐)/.test(t) ||
    /^(?:把|将)?.+(?:算到|算作|归为|属于|应该是|是)(?:早餐|午餐|晚餐|加餐)的?$/.test(t)) return "edit";
}

export function dayCommand(raw:string, view:LedgerView, id:string, transfer?:Transfer): DayAnswer | undefined {
  const t=normalize(raw).replace(/今天|今日|已入账的?|账本里?的?/g,"");
  const entries=view.entries.filter(e=>e.status==="recorded" && e.day===view.day);
  const labels=(t.match(mealPattern)??[]).map(mealId);
  const [first,second]=labels;
  if (query.test(normalize(raw))) return {reply:summary(view,entries,first)};
  if (!entries.length) return {reply:"今天还没有已入账的记录。"};
  if (shortcut(raw)===gapQuestion) return {reply:goalGaps(view,entries)};
  if (shortcut(raw)===mealQuestion) return {reply:highestMeal(entries)};
  const move=(from:Meal,to:Meal,items:Entry[]) => ({
    ...previewChange(view.day,entries,items,{op:"move",meal:to},id), transfer:{from,to}
  });
  if (transfer && /^(只有|除了|全部|都|剩下|其他)/.test(t)) {
    const {from,to}=transfer;
    const source=entries.filter(e=>e.meal===from);
    const exception=/^(?:只有|除了)(.+?)(?:是|属于|算|留在|算作)?(?:早餐|午餐|晚餐|加餐)的?$/.exec(t);
    if (exception && first===from) {
      const keep=source.filter(e=>e.name.toLowerCase().includes(exception[1].toLowerCase()));
      if(!keep.length) return {reply:"没找到要保留的菜，请核对菜名。",transfer};
      return move(from,to,source.filter(e=>!keep.includes(e)));
    }
    if (/^(全部|都)(移过去|移到.+|是的)?$/.test(t) && (!first||first===to)) return move(from,to,source);
  }
  if (first && second && first!==second && /(?:算到|记到|算在|记在|放到).+(?:去了?|里了|了)$/.test(t)) {
    const source=entries.filter(e=>e.meal===second);
    if (!source.length) return {reply:mealName(second)+"没有已入账的菜品。"};
    return {reply:mealName(second)+"有"+source.map(describe).join("、")+"。哪些要移到"+mealName(first)+"？可以说「全部」，也可以告诉我哪些要留在"+mealName(second)+"。",transfer:{from:second,to:first}};
  }
  const candidates=first ? entries.filter(e=>e.meal===first) : entries;
  const all=/^(?:请|帮我)?(?:把|将)?(?:删除|删掉|清空)?(?:整个|整顿|全部)?(?:早餐|午餐|晚餐|加餐)(?:全部|整餐|都)?(?:删除|删掉|清空)?$/.test(t);
  if (all && /删|清空/.test(t)) return previewChange(view.day,entries,candidates,{op:"delete"},id);
  if (first && second && /^(?:请|帮我)?(?:把|将)?(?:早餐|午餐|晚餐|加餐)(?:全部|整餐|都)?(?:移到|改成|挪到|移至|改为|改到|转到)(?:早餐|午餐|晚餐|加餐)$/.test(t))
    return move(first,second,candidates);
  const serving=/(?:改成|改为|改到|调成|改至)(\d+(?:\.\d+)?)(克|g|毫升|ml)$/i.exec(t);
  const remove=/删|去掉|剔除/.test(t);
  const target=!serving && !remove && first && t.endsWith(mealName(second??first)) ? second??first : undefined;
  const scope=target && !second ? entries : candidates;
  const name=t.replace(mealPattern,"").replace(/^(?:请|帮我)?(?:把|将)?(?:删除|删掉|去掉|剔除)?(?:我的|的)?/,"")
    .replace(/(?:改成|改为|改到|调成|改至|移到|移至|挪到|转到|算到|归到|删除|删掉|去掉)(?:\d+(?:\.\d+)?(?:克|g|毫升|ml))?$/i,"");
  if (!name || (!serving && !remove && !target)) return;
  // Partial names can identify another dish (e.g. a plain vs mixed grain).
  // Let the server resolve them against the conversation before any preview.
  const hits=scope.filter(e=>e.name.toLowerCase()===name.toLowerCase());
  if (hits.length>1) return {reply:"找到多条记录，请指定餐次和菜名。"+hits.map(e=>mealName(e.meal)+" · "+describe(e)).join("、")};
  if (!hits.length) return;
  if (serving) {
    const amount = Number(serving[1]);
    if (amount <= 0 || amount > 50000) return {reply:"请核对实际份量。"};
    const op = /^(毫升|ml)$/i.test(serving[2]) ? "milliliters" : "grams";
    return previewChange(view.day, entries, hits, {op, amount}, id);
  }
  return previewChange(view.day,entries,hits,
    remove ? {op:"delete"} : {op:"move",meal:target!},id);
}

// Resolve "这是昨天吃的" against the actual last save receipt, not a dish
// that happens to exist on the destination date.
export function receiptMove(source:LedgerView, target:LedgerView, receipt:string, raw:string, requestId:string):DayAnswer {
  const entries = source.entries.filter(e=>e.status==="recorded" && e.day===source.day);
  const other = target.entries.filter(e=>e.status==="recorded" && e.day===target.day);
  const groups = new Map<string,Entry[]>();
  for (const e of entries) {
    const key = e.groupId ?? e.id;
    const group = groups.get(key) ?? [];
    group.push(e);
    groups.set(key,group);
  }
  const hits = [...groups.values()].filter(group => {
    const kcal = Math.round(group.reduce((sum,e)=>sum+(e.nutrition.kcal??0),0));
    return receipt === "已记入 "+source.day+" "+mealName(group[0].meal)+" · "+
      group.map(e=>e.name).join("、")+" · "+kcal+" kcal";
  });
  const selected = hits[0];
  const specified = normalize(raw).match(/早餐|午餐|晚餐|加餐/);
  if (hits.length!==1 || !selected.length || (specified && specified[0]!==mealName(selected[0].meal)))
    return {reply:"没能唯一确定要改的记录。请写明餐次和食物名，例如「把今天加餐的蛋白粉移到昨天」。"};
  const duplicate = selected.some(e=>other.some(o=>e.meal===o.meal && similarDish(e.name,o.name)));
  return {
    reply: selected.map(describe).join("、")+"，从 "+source.day+" 移至 "+target.day+"，保留"+mealName(selected[0].meal)+"和原份量。"+
      (duplicate ? "目标餐次已有相似食物，请核对是否重复。" : ""),
    change:{
      kind:"reviseDay",day:source.day,requestId,snapshot:"",entryIds:selected.map(e=>e.id),
      correctionText:source.shareWording ? [raw] : undefined,
      revision:{op:"batch",edits:selected.map(e=>({id:e.id,day:target.day})),
        snapshots:{[source.day]:daySnapshot(entries),[target.day]:daySnapshot(other)}},
    },
  };
}
