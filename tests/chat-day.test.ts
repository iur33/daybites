import { test } from "node:test";
import assert from "node:assert/strict";
import { feedbackDraft, missingPhotoFood, selectedPhotoTurn, replyText, mergeTurns, snapshot, windowContext } from "../src/lib/chat-window";
import { isNutritionQuestion } from "../src/lib/nutrition-chat";
import { applyMutation } from "./python-ledger";
import { mutationSchema, type Entry, type Ledger } from "../src/lib/journal";
import { previewChange } from "../src/lib/day-chat";

const day = "2026-12-18";
const row: Entry = {
  day,
  meal: "lunch",
  id: crypto.randomUUID(),
  groupId: crypto.randomUUID(),
  createdAt: new Date().toISOString(),
  name: "米饭",
  weight: "cooked",
  amount: 120,
  unit: "g",
  status: "recorded",
  category: "food",
  source: "estimate",
  note: "熟重",
  explicitAmount: true,
  nutrition: {
    kcal: 156,
    protein: 3,
    carbs: 33,
    fat: 0.4,
    sodiumMg: null,
    fiberG: 1,
  },
};

test("换菜只更改指定行，保留原餐次，拒绝过期预览和多行替换", () => {
  const other = { ...row, id: crypto.randomUUID(), name: "青菜" };
  const ledger: Ledger = {
    entries: [row, other],
    skipped: [],
    goals: { kcal: null, protein: null, carbs: null, fat: null },
  };
  const food = {
    ...row,
    name: "红薯",
    amount: 120,
    unit: "g" as const,
    source: "estimate" as const,
    nutrition: { ...row.nutrition, kcal: 112 },
  };
  const op = { op: "replace" as const, food };
  const plan = previewChange(
    day,
    ledger.entries,
    [row],
    op,
    crypto.randomUUID(),
  );
  assert.match(plan.reply, /米饭.*红薯/);
  assert.equal(
    previewChange(day, ledger.entries, [row, other], op, crypto.randomUUID())
      .change,
    undefined,
  );
  const parsed = mutationSchema.parse(plan.change);
  if (parsed.kind !== "reviseDay") throw Error();
  const next = applyMutation(ledger, parsed);
  assert.equal(next.entries.length, 2);
  assert.equal(next.entries[0].name, "红薯");
  assert.equal(next.entries[0].meal, row.meal);
  assert.equal(next.entries[0].id, row.id);
  assert.deepEqual(next.entries[1], other);
  assert.equal(row.name, "米饭");
  assert.throws(() => applyMutation(next, parsed), /账本已变动/);
  assert.equal(isNutritionQuestion("能不能帮我把米饭换成红薯？"), false);
  assert.equal(isNutritionQuestion("如果换成红薯差多少？"), true);
});

test("旧对话隐藏署名，保留复核状态和正文里的模型名称", () => {
  assert.equal(replyText("DeepSeek · 已复核 · 你好"),"已复核 · 你好");
  assert.equal(replyText("DayBites · 你好"),"你好");
  assert.equal(replyText("2026-12-19 · DeepSeek · 你好"),"2026-12-19 · 你好");
  assert.equal(replyText("回复使用 DeepSeek 分析"),"回复使用 DeepSeek 分析");
});

test("只有本轮明确选中的同日照片可复查，文字不能推选历史图片", () => {
  const first = {day, id:"one", photoCount:2, ask:"昨天晚餐", answer:"我来复查原图。"};
  const last = {day, id:"two", photoCount:1, ask:"再看前一组", answer:"复查照片"};
  const turns = [first, last];
  assert.equal(selectedPhotoTurn(turns,day), undefined);
  assert.equal(selectedPhotoTurn(turns,day,"one"), first);
  assert.equal(selectedPhotoTurn(turns,day,"two"), last);
  assert.equal(selectedPhotoTurn(turns,day,"missing"), undefined);
  assert.equal(selectedPhotoTurn([{...last,photoCount:0}],day,"two"), undefined);
  assert.equal(selectedPhotoTurn(turns,"2026-12-19","one"), undefined);
});

test("反馈只预填用户的文字，区分普通提问和补估", () => {
  assert.equal(feedbackDraft("图里的水果漏了。我要反馈"), "图里的水果漏了");
  assert.equal(feedbackDraft("我要反馈"), "");
  assert.equal(feedbackDraft("不用反馈"), undefined);
  assert.equal(feedbackDraft("反馈：图片太小"), "图片太小");
  assert.equal(isNutritionQuestion("你自己估算一下啊？"),false);
  assert.equal(isNutritionQuestion("能不能按图估算一下？"),true);
  const photo = {day, ask:"还有三个鸡蛋", answer:"图中水果未计入", photoCount:1};
  assert.equal(missingPhotoFood(photo), true);
  assert.equal(missingPhotoFood({...photo,ask:"只记鸡蛋"}),false);
});
