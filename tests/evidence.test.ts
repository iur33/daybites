import { test } from "node:test";
import assert from "node:assert/strict";
import { draftMealCorrection, inferMeal, statedMeal } from "../src/lib/lab";

test("单餐句尾的明确餐次优先于时间，否定、问句和多餐不套用", () => {
  assert.equal(inferMeal("水果和蛋白粉，算是加餐吧", [], 19), "snack");
  assert.equal(inferMeal("面包记作早餐。", [], 21), "breakfast");
  assert.equal(statedMeal("水果不要算作晚餐"), undefined);
  assert.equal(inferMeal("又吃了一片面包当夜宵", [], 12), "snack");
  assert.equal(statedMeal("两颗鸡蛋当早餐"), "breakfast");
  assert.equal(statedMeal("不拿水果当早餐"), undefined);
  assert.equal(statedMeal("不加糖牛奶当早饭"), "breakfast");
  assert.equal(statedMeal("能不能拿牛奶当晚餐？"), undefined);
  assert.equal(statedMeal("水果算是晚餐吗？"), undefined);
  assert.equal(statedMeal("午餐米饭，水果记为加餐"), "lunch");
});

test("只更正草稿餐次，排除新食物、否定和问句", () => {
  assert.equal(draftMealCorrection("刚刚这个是午餐"), "lunch");
  assert.equal(draftMealCorrection("这顿是晚餐。"), "dinner");
  assert.equal(draftMealCorrection("改成夜宵"), "snack");
  for (const text of ["这不是早餐", "午餐肉", "刚才是晚餐吗？", "早餐加一个鸡蛋"]) {
    assert.equal(draftMealCorrection(text), undefined);
  }
});
