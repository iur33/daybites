import { nextAmount, type Food } from "./journal";

export type Turn = { id?:string; photoCount?:number; photoText?:string; day: string; ask: string; answer: string; snapshot?: string };
// Older turns include the provider name in the stored reply.
export function replyText(answer: string) {
  return answer.replace(/^((?:\d{4}-\d{2}-\d{2} · |拟修改 · )?)(?:DeepSeek|DayBites)\s*·\s*/i, "$1");
}
export const contextLimit = 144000;

export function mergeTurns(saved: Turn[], recent: Turn[], day:string) {
  const seen=new Set<string>();
  return [...saved,...recent].filter(t=>{
    if(t.day!==day || (t.id && seen.has(t.id))) return false;
    if(t.id) seen.add(t.id);
    return true;
  });
}

export function snapshot(items: Food[]) {
  return items.map(f => {
    const { kcal, protein, carbs, fat, sodiumMg, fiberG } = f.nutrition;
    return [f.name, f.amount == null ? "" : f.amount + f.unit, kcal, protein, carbs, fat, sodiumMg, fiberG, f.mealHint??"", f.note].join("/");
  }).join("；");
}

// Keep complete exchanges, including local matches and confirmations. Never replay old files.
export function windowContext(turns: Turn[], day: string) {
  const lines: string[] = [];
  let size = 0;
  for (let i = turns.length - 1; i >= 0; i--) {
    const t = turns[i];
    if (t.day !== day) continue;
    const line = JSON.stringify({ 用户: t.ask, 回复: t.answer, 照片解析: t.photoText, 当时明细: t.snapshot });
    size += line.length + 1;
    if (size > contextLimit) break;
    lines.push(line);
  }
  return lines.reverse().join("\n");
}

// Only edit an unambiguous target. More complex corrections go to the model.
export function editDraft(raw: string, foods: Food[]) {
  if (!foods.length) return;
  const text = raw.normalize("NFKC").replace(/\s+/g, "").replace(/[。!]+$/, "").replace(/^(?:帮我|请)?把?/, "");
  if (/^(?:清空草稿|放弃草稿|取消草稿|不要这顿了|这顿不记了|全部删掉|都没吃|全删了)$/.test(text)) return [];
  const remove = /^(?:去掉|删掉|删除|移除|没吃|不要)(.+)$/.exec(text) ?? /^(.+?)(?:没吃|不要了|删掉|去掉|不记了)$/.exec(text);
  const grams = /^(.+?)?(?:改为|改成|改到|调整到|只吃了|实际吃了|是)(\d+(?:\.\d+)?)(?:克|g)$/i.exec(text);
  if (!remove && !grams) return;
  const name = (remove ?? grams)![1];
  const hits = foods.filter(f => !name || f.name === name);
  if (hits.length !== 1) return;
  if (remove) return foods.filter(f => f !== hits[0]);
  const amount = Number(grams![2]);
  if (hits[0].unit === "g" && amount >= 0.001 && amount <= 50000)
    return foods.map(f => f === hits[0] ? nextAmount(f, amount) : f);
}

// Only the explicit, still-visible user selection can authorize a photo
// review. The service independently verifies ownership, expiry and group size.
export function selectedPhotoTurn(turns: Turn[], day: string, selected?: string) {
  if (!selected) return;
  return turns.find(t => t.day === day && t.id === selected && t.photoCount);
}

export function feedbackDraft(raw:string) {
  if (/不想反馈|不要反馈|不用反馈|不反馈/.test(raw)) return;
  const request = /(?:^|[，,。!！\s])(?:我想要?|我要|帮我|我来|我想提个)?(?:提个|提交|打开)?(?:意见)?反馈[。！!\s]*$/;
  if (request.test(raw)) return raw.replace(request, "").trim();
  const prefix = /^(?:我要|我想|提交)?(?:意见)?反馈[：:]\s*/;
  if (prefix.test(raw)) return raw.replace(prefix, "").trim();
}

export function missingPhotoFood(turn?:Turn) {
  return !!turn?.photoCount && /补齐图中食物|未计入|没计入|未算入|还没记入|没有计入/.test(turn.answer)
    && !/只记|只算|不记|不要|不用|没吃|不吃|订单|只看/.test(turn.ask);
}
