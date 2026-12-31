import { test } from "node:test";
import assert from "node:assert/strict";
import { applyMutation } from "./python-ledger";
import { receiptMove, dayCommand, dayIntent, dayShortcuts } from "../src/lib/day-chat";
import { mutationSchema, type Entry, type LedgerView } from "../src/lib/journal";

const day="2026-12-16";
function entry(name:string,meal:Entry["meal"]="snack"):Entry {
  return {id:crypto.randomUUID(),groupId:crypto.randomUUID(),day,meal,name,amount:100,unit:"g",
    weight:"unknown",note:"",category:"food",source:"estimate",explicitAmount:false,
    status:"recorded",createdAt:new Date().toISOString(),nutrition:{kcal:100,protein:10,carbs:12,fat:2,sodiumMg:30,fiberG:1}};
}
const view:LedgerView={entries:[entry("FoYes 蛋白粉"),entry("米饭"),entry("牛肉水饺"),entry("鸡蛋","breakfast")],
  skipped:[],day,analysisEnabled:true,undoToken:null,goals:{kcal:1800,protein:100,carbs:200,fat:60}};
const ask=(t:string)=>dayCommand(t,view,crypto.randomUUID())!;
test("空草稿下查询实际记录并两轮纠正，移动保留营养、ID与无关餐次",()=>{
  const q="看我今天的数据";
  assert.equal(dayIntent(q,false),"read");
  assert.match(ask(q).reply,/400kcal/);
  const first="你把我的晚餐算到加餐里去了";
  assert.equal(dayIntent(first,false),"edit");
  const response=ask(first);
  assert.deepEqual(response.transfer,{from:"snack",to:"dinner"});
  assert.equal(response.change,undefined);
  const next="只有蛋白粉是加餐的";
  assert.equal(dayIntent(next,false,response.transfer),"edit");
  const plan=dayCommand(next,view,crypto.randomUUID(),response.transfer)!.change!;
  mutationSchema.parse(plan);
  const changed=applyMutation(view,plan);
  assert.deepEqual(changed.entries.map(e=>e.meal),["snack","dinner","dinner","breakfast"]);
  assert.deepEqual(changed.entries.map(e=>[e.id,e.nutrition]),view.entries.map(e=>[e.id,e.nutrition]));
  assert.throws(()=>applyMutation(changed,plan),/账本已变动/);
});
test("修改克重重算，删除单品和整餐，不能跨天或修改试算",()=>{
  const change=ask("把加餐的米饭改成120克").change!;
  assert.equal(applyMutation(view,change).entries[1].nutrition.protein,12);
  assert.equal(applyMutation(view,ask("删除加餐的米饭").change!).entries.length,3);
  assert.equal(applyMutation(view,ask("删除加餐").change!).entries.length,1);
  assert.equal(applyMutation(view,ask("把加餐的米饭移到晚餐").change!).entries[1].meal,"dinner");
  assert.throws(()=>applyMutation(view,{...change,day:"2026-12-15"}));
  assert.throws(()=>applyMutation({...view,entries:view.entries.map(e=>({...e,status:"trial"}))},change));
});
test("草稿、只读假设和同名歧义不误改",()=>{
  assert.equal(dayIntent("如果删除米饭会怎样？",false),undefined);
  assert.equal(dayIntent("米饭改成130克",true),undefined);
  const ambiguous=dayCommand("删除米饭",{...view,entries:[...view.entries,entry("米饭","lunch")]},crypto.randomUUID());
  assert.match(ambiguous!.reply,/多条/);
  assert.equal(ambiguous!.change,undefined);
});

test("主页快捷查询只读当天记录，区分目标和钠上限", () => {
  for (const question of dayShortcuts) {
    assert.equal(dayIntent(question, false), "read");
    assert.equal(ask(question).change, undefined);
    assert.match(dayCommand(question, {...view,entries:[]}, "test")!.reply, /没有已入账/);
  }
  const gaps = ask("离目标还差多少？").reply;
  assert.match(gaps,/热量 · 还差 1400kcal/);
  assert.match(gaps,/钠上限 · 距上限 1880mg/);
  assert.match(ask("哪餐热量最高？").reply,/加餐热量最高，300 kcal/);
});
test("热量并列或缺项时避免误报唯一最高餐次", () => {
  const pair = [entry("面包","breakfast"),entry("牛奶","lunch")];
  const compare = () => dayCommand("哪餐热量最高？", {...view,entries:pair}, "test")!.reply;
  assert.match(compare(), /并列/);
  pair[0].nutrition.kcal = null;
  assert.match(compare(), /缺少热量/);
});

test("刚记入的加餐更正为昨天，预览只移动回执对应的一组，冲突和重名拒绝",()=>{
  const yesterday="2026-12-15";
  const dinner={...entry("四宝饭","dinner"),day:yesterday};
  const target={...view,day:yesterday,entries:[dinner]};
  const receipt="已记入 "+day+" 加餐 · FoYes 蛋白粉 · 100 kcal";
  const preview=receiptMove(view,target,receipt,"这是昨天吃的",crypto.randomUUID());
  const change=preview.change!;
  mutationSchema.parse(change);
  assert.deepEqual(change.entryIds,[view.entries[0].id]);
  assert.equal(view.entries[0].day,day);
  const after=applyMutation({...view,entries:[...view.entries,dinner]},change);
  assert.deepEqual(after.entries,[{...view.entries[0],day:yesterday},...view.entries.slice(1),dinner]);
  assert.throws(()=>applyMutation(view,change),/账本已变动/);
  assert.equal(receiptMove(view,target,receipt,"这个早餐是昨天吃的",crypto.randomUUID()).change,undefined);
  const ambiguous={...view,entries:[...view.entries,entry("FoYes 蛋白粉")]};
  assert.equal(receiptMove(ambiguous,target,receipt,"这是昨天吃的",crypto.randomUUID()).change,undefined);
});

test("已记容量按原始标签重算，混用克和毫升时预览与保存都拒绝", () => {
  const original = { ...entry("燕麦饮", "breakfast"), amount:250, unit:"mL" as const };
  const ledger = { ...view, entries:[original] };
  const edit = (t: string) => dayCommand(t, ledger, crypto.randomUUID())!;
  assert.equal(edit("把早餐燕麦饮改为100克").change, undefined);
  const first = edit("把早餐燕麦饮改为100毫升");
  const command = first.change!;
  assert.match(first.reply, /100mL/);
  assert.equal(command.revision.op, "milliliters");
  assert.equal(mutationSchema.safeParse(command).success, true);
  const saved = applyMutation(ledger, command).entries[0];
  assert.deepEqual([saved.unit, saved.amount, saved.nutrition.kcal], ["mL", 100, 40]);
  const batch = { op:"batchWithVolume" as const, snapshots:{[day]:command.snapshot},
    edits:[{id:original.id, milliliters:150}] };
  const legacy = {...command,revision:{...batch,op:"batch" as const}};
  assert.equal(mutationSchema.safeParse(legacy).success, false);
  assert.throws(() => applyMutation(ledger, legacy), /单位/);
  assert.equal(mutationSchema.safeParse({...command,revision:batch}).success, true);
  const amended = applyMutation(ledger, { ...command, revision:batch }).entries[0];
  assert.equal(amended.nutrition.kcal, 60);
  const mixed = {...command,revision:{...batch,edits:[{...batch.edits[0],grams:150}]}};
  assert.equal(mutationSchema.safeParse(mixed).success, false);
  assert.throws(() => applyMutation(ledger,mixed), /单位/);
  assert.throws(() => applyMutation(ledger,{...command,revision:{op:"grams", amount:100}}), /单位/);
});
