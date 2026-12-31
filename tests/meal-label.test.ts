import assert from "node:assert/strict";
import test from "node:test";
import { applyMealLabels } from "../src/lib/meal-label";
import { applyMutation } from "./python-ledger";
import { fast, reconcile } from "../src/lib/lab";
import { emptyNutrition, nextAmount, type Food } from "../src/lib/journal";

const powder: Food = {name:"蛋白粉", amount:250, unit:"g", category:"drink", nutrition:{...emptyNutrition,kcal:120},
  source:"estimate",weight:"unknown",explicitAmount:false,note:"估算"};
const fruit: Food = {...powder, name:"水果", amount:100, category:"food"};
const raw="加餐：一个水果，一杯蛋白粉（蛋白粉30g，每百克1662kj，84.3g蛋白质）";

test("混合加餐仅保存用户提供的蛋白粉标签，改克重和后续记餐均按标签折算",async()=>{
  const foods=applyMealLabels(raw,[fruit,powder],[]);
  assert.equal(foods[0],fruit);
  assert.equal(foods[1].amount,30);
  assert.deepEqual(foods[1].nutrition,{kcal:119.16,protein:25.29,fat:null,carbs:null});
  const edited=nextAmount(foods[1],40);
  assert.equal(edited.nutrition.protein,33.72);
  const changed=await reconcile([{...powder,amount:40}],[],foods);
  assert.equal(changed.foods[0].source,"label");
  const pending=applyMutation({entries:[],skipped:[],goals:emptyNutrition},{kind:"save",status:"recorded",day:"2026-12-16",meal:"snack",requestId:crypto.randomUUID(),changes:foods.map(food=>({food,entryId:null,askToRemember:true}))});
  assert.equal(pending.products?.length,0);
  assert.equal(pending.suggestions?.length,1);
  const decision = {kind:"answerSuggestion" as const,entryId:pending.suggestions![0].id,requestId:crypto.randomUUID()};
  const declined=applyMutation(pending,{...decision,accept:false});
  assert.equal(declined.products?.length,0);
  assert.equal(declined.suggestions?.length,0);
  assert.deepEqual(declined.entries,pending.entries);
  const ledger=applyMutation(pending,{...decision,accept:true});
  assert.equal(ledger.products?.length,1);
  assert.equal(ledger.products?.[0].basis.nutrition.kcal,397.2);
  assert.equal(applyMealLabels(raw,[powder],ledger.products!)[0],powder);
  const repeat=await fast("蛋白粉30g","snack",{...ledger,day:"2026-12-16",undoToken:null,analysisEnabled:false});
  assert.ok(repeat?.foods[0].fromLibrary);
  assert.equal(repeat.foods[0].nutrition.protein,25.29);
});
test("不把估算或其他食品的营养信息存进食品库",()=>{
  for(const text of ["一杯蛋白粉30g","蛋白粉，另外酸奶每100克350千焦","蛋白粉每百克3000大卡"])
    assert.equal(applyMealLabels(text,[powder],[])[0],powder);
  const [food]=applyMealLabels("30克蛋白粉，每100g能量397千卡，蛋白质84.3克，脂肪2g",[powder],[]);
  assert.equal(food.amount,30);
  assert.equal(food.basis?.nutrition.fat,2);
});

test("剩汤只影响对应食品，保存时钠保持未知，明确喝完可重新匹配完整标签", async () => {
  const { applySoupStatus } = await import("../src/lib/soup");
  const nutrition = { kcal: 400, protein: 8, fat: 16, carbs: 56, sodiumMg: 1600, fiberG: 2 };
  const noodles: Food = { ...fruit, name: "汤面", nutrition, partialSoup: true };
  const product = {
    id: crypto.randomUUID(), name: noodles.name, category: noodles.category,
    source: "label" as const, aliases: [], basis: { unit: "g" as const, amount: 100, nutrition },
  };
  const foods = [noodles, { ...fruit, nutrition: { ...fruit.nutrition, sodiumMg: 3 } }];
  assert.ok(applySoupStatus(foods, [], "汤面只喝一半汤，还吃了水果"));
  const result = await reconcile(foods, [product], []);
  assert.equal(result.matched, true);
  assert.equal(result.foods[0].basis?.nutrition.sodiumMg, null);
  assert.equal(result.foods[1].nutrition.sodiumMg, 3);
  const saved = applyMutation({ entries: [], skipped: [], goals: emptyNutrition, products: [product] }, {
    kind: "save", status: "recorded", day: "2026-12-19", meal: "lunch",
    requestId: crypto.randomUUID(), changes: result.foods.map(food => ({ food, entryId: null })),
  });
  assert.equal(saved.entries.find(f => f.name === noodles.name)?.nutrition.sodiumMg, null);
  assert.equal(saved.products?.[0].basis.nutrition.sodiumMg, 1600);

  const updated = [{ ...noodles }];
  assert.equal(applySoupStatus(updated, result.foods, "汤也喝完了"), false);
  const full = await reconcile(updated, [product], result.foods);
  assert.equal(full.foods[0].nutrition.sodiumMg, 1600);
});

test("按毫升标注的饮料只和实际容量配对，单位相反时不覆盖其他数据", async () => {
  const drink: Food = { ...powder, name: "燕麦饮", unit: "mL", amount: 170 };
  const basis = "每100毫升40千卡，蛋白质1.2克";
  for (const text of ["燕麦饮150mL，", "150毫升燕麦饮，"]) {
    const [f, other] = applyMealLabels(text + basis, [drink, fruit], []);
    assert.deepEqual([f.amount, f.unit, f.nutrition.kcal, f.basis?.unit], [150, "mL", 60, "mL"]);
    assert.equal(nextAmount(f, 300).nutrition.protein, 3.6);
    assert.equal(other, fruit);
  }
  for (const text of ["燕麦饮150克，" + basis, "150g燕麦饮，" + basis, "燕麦饮150毫升，每百克40千卡"]) {
    assert.equal(applyMealLabels(text, [drink], [])[0], drink);
  }
  const measured: Food = { ...drink, unit: "g" };
  const result = await reconcile([measured], [{
    name:drink.name, aliases:[], id:"volume", category:"drink", source:"label",
    basis:{ amount:100, unit:"mL", nutrition:{...emptyNutrition, kcal:40} },
  }], []);
  assert.equal(result.matched, false);
  assert.deepEqual(result.foods, [measured]);
});
