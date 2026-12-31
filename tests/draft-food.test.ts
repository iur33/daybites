import test from "node:test";
import assert from "node:assert/strict";
import { asManual, blankFood, changeUnit, portionFor, replaceServing, resizeFood, stepServing, validServing } from "../src/lib/draft-food";
import { emptyNutrition, type Food } from "../src/lib/journal";

const nutrition = { ...emptyNutrition, kcal: 283.4, fat: 15.7 };
const serving: Food = {
  ...blankFood("烤鸡腿"), amount: 135, weight: "cooked", source: "estimate",
  nutrition, mealHint: "lunch", basis: { amount: 135, unit: "g", nutrition },
  catalog: { code: "us:chicken", gross: 180, discard: 50, oil: 5 },
};

test("改份量沿用原始计算依据，保留未知营养，重开做法不重复加油", () => {
  const twice = resizeFood(resizeFood(serving, 1), 270);
  assert.deepEqual(twice.nutrition, { ...emptyNutrition, kcal: 566.8, fat: 31.4 });
  assert.deepEqual(portionFor(twice, "us:chicken"), { code: "us:chicken", gross: 360, discard: 100, oil: 10 });
  assert.deepEqual(portionFor(twice, "recipe:other"), { code: "recipe:other", gross: 260 });
  assert.equal(serving.amount, 135);
  assert.equal(serving.catalog?.oil, 5);
});

test("手改营养后不可复用标签、范围和旧配方，餐次和手写备注保留", () => {
  const edited = asManual({ ...serving, source: "label", fromLibrary: true, estimateRange: [200, 300] });
  assert.equal(edited.source, "manual");
  for (const key of ["basis", "catalog", "fromLibrary", "estimateRange"]) assert.equal(key in edited, false);
  assert.equal(edited.mealHint, "lunch");
  assert.equal(asManual({ ...edited, note: "鸡皮留了一半" }).note, "鸡皮留了一半");
  const resized = resizeFood({ ...edited, nutrition: { ...nutrition, kcal: 222 } }, 270);
  assert.equal(resized.nutrition.kcal, 444);
  assert.equal(resized.nutrition.protein, null);
  assert.ok(!validServing({ ...edited, nutrition: { ...nutrition, sodiumMg: 100001 } }));
});

test("手写备注独立于营养来源，换成另一种食物时不沿用", () => {
  const noted: Food = { ...serving, note: "酱料单放", noteEdited: true };
  assert.equal(asManual({ ...serving, note:"参考克重" }).note, "");
  assert.equal(asManual(noted).note, noted.note);
  assert.equal(changeUnit(noted, "mL").note, noted.note);
  assert.equal(replaceServing(noted, serving).note, noted.note);
  assert.equal(replaceServing(noted, blankFood("牛奶")).note, "");
  assert.equal(replaceServing({ ...noted, note:"" }, { ...serving, note:"旧说明" }).note, "");
});

test("换单位只使用已知换算，不假设克与毫升等价", () => {
  const reset = changeUnit(serving, "mL");
  assert.equal(reset.amount, null);
  assert.deepEqual(reset.nutrition, emptyNutrition);
  assert.equal(reset.catalog, undefined);
  const product: Food = {
    ...blankFood("牛奶"), unit: "杯", amount: 2, nutrition,
    basis: { amount: 100, unit: "mL", nutrition, portion: { unit: "杯", size: 200 } },
  };
  const converted = changeUnit(product, "mL");
  assert.equal(converted.amount, 400);
  assert.deepEqual(converted.nutrition, nutrition);
  assert.equal(changeUnit(converted,"杯").amount, 2);
});

test("旧手动草稿换做法保留备注，换菜或旧的自动估算不继承", () => {
  const old = { ...blankFood(serving.name), note: "佐料另放" };
  const next = { ...serving, note: "新估算" };
  const same = replaceServing(old, next);
  assert.equal(same.note, old.note);
  assert.equal(same.noteEdited, true);
  assert.equal(asManual(same).note, old.note);
  assert.equal(replaceServing(old, { ...next, name: "热牛奶" }).note, next.note);
  assert.equal(replaceServing({ ...serving, note: "旧估算" }, next).note, next.note);
  assert.equal(replaceServing({ ...serving, noteEdited: true, note: "" }, next).note, "");
});

test("步进保留小数和原始营养依据，饮品按毫升，计件食物按原单位", () => {
  const decimal = resizeFood(serving, 135.5);
  const up = stepServing(decimal, decimal.amount, 1)!;
  assert.equal(up.amount, 145.5);
  assert.deepEqual(up.basis, serving.basis);
  assert.equal(up.nutrition.protein, null);
  assert.deepEqual(stepServing(up, up.amount, -1)?.nutrition, decimal.nutrition);
  assert.equal(stepServing({ ...blankFood("饮品"), unit: "mL", amount: 110 }, 110, -1)?.amount, 100);
  assert.equal(stepServing({ ...blankFood("面包"), unit: "片", amount: 1.5 }, 1.5, 1)?.amount, 2.5);
  for (const current of [10, 3.5, null, 0, -1, NaN]) assert.equal(stepServing(serving, current, -1), undefined);
  // Check the amount and nutrient caps independently. Scaling this particular
  // recipe to 50 kg already exceeds the 100,000 kcal limit.
  assert.equal(stepServing(serving, 49990, 1), undefined);
  const lowEnergy = { ...blankFood("青菜"), amount: 100, nutrition: { ...emptyNutrition, kcal: 22 } };
  assert.equal(stepServing(lowEnergy, 49991, 1), undefined);
  assert.equal(stepServing(lowEnergy, 49990, 1)?.amount, 50000);
});
