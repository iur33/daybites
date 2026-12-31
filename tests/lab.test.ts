import test from "node:test";
import assert from "node:assert/strict";
import { fast, resize, total } from "../src/lib/lab";
import { emptyNutrition, type LedgerView } from "../src/lib/journal";
const today: LedgerView = {
  day: "2026-12-16",
  entries: [],
  skipped: [],
  goals: emptyNutrition,
  undoToken: null,
  analysisEnabled: false,
};
test("熟米饭按每 100 克 150 千卡估算，用户提供的数值优先", async () => {
  for (const text of ["100g米饭", "熟白米饭100克", "100克白饭"]) {
    const [rice] = (await fast(text, "lunch", today))!.foods;
    assert.equal(rice.nutrition.kcal, 150);
    assert.equal(nextAmount(rice, 80).nutrition.kcal, 120);
  }
  assert.equal(total((await fast("米饭 138大卡", "lunch", today))!.foods), 138);
  const custom: LedgerView = { ...today, products: [{
    id: "rice", name: "米饭", category: "food", source: "label", aliases: [],
    basis: { unit: "g", amount: 100, nutrition: { ...emptyNutrition, kcal: 125 } },
  }] };
  assert.equal(total((await fast("100g米饭", "lunch", custom))!.foods), 125);
});
test("本地拆分餐食，单项减半不动鸡腿", async () => {
  const draft = (await fast("一个鸡腿，半碗米饭", "lunch", today))!.foods;
  assert.equal(total(draft), 323);
  const changed = resize("米饭只吃了一半", draft)!;
  assert.deepEqual(
    changed.map((f) => f.amount),
    [1, 0.25],
  );
  assert.equal(total(changed), 266);
  assert.equal(await fast("鸡腿和陌生菜", "lunch", today), undefined);
  assert.equal(await fast("没吃鸡腿", "lunch", today), undefined);
});
test("手动总热量、本地复用和试算隔离", async () => {
  const f = (await fast("招牌饭 520大卡", "lunch", today))!.foods[0];
  const prev: LedgerView = {
    ...today,
    entries: [
      {
        ...f,
        id: "a",
        day: "2026-12-15",
        groupId: "b",
        createdAt: "",
        status: "recorded",
        meal: "lunch",
      },
    ],
  };
  assert.equal(
    total((await fast("和昨天一样", "lunch", today, prev))!.foods),
    520,
  );
  assert.equal(
    total((await fast("半份招牌饭", "lunch", today, prev))!.foods),
    260,
  );
  prev.entries[0].status = "trial";
  assert.equal(
    total((await fast("和昨天一样", "lunch", today, prev))!.foods),
    0,
  );
});
import { inferMeal } from "../src/lib/lab";
test("时间和食物推断餐次，显式补记和纠正优先", async () => {
  const eggs = (await fast("早上吃了两个鸡蛋", "breakfast", today))!.foods;
  const coffee = (await fast("一杯美式", "snack", today))!.foods;
  const lunch = (await fast("鸡腿和米饭", "lunch", today))!.foods;
  assert.equal(inferMeal("早上吃了两个鸡蛋", eggs, 19), "breakfast");
  assert.equal(inferMeal("一杯美式", coffee, 13), "snack");
  assert.equal(inferMeal("", lunch, 13), "lunch");
  assert.equal(inferMeal("下午3点", lunch, 19), "lunch");
  assert.equal(inferMeal("这是午餐", coffee, 22), "lunch");
  assert.equal(inferMeal("", lunch, 19), "dinner");
  assert.equal(inferMeal("23:00", lunch, 11), "snack");
});
import { reconcile } from "../src/lib/lab";
test("照片拆分后，匹配到本人标签时按份量换算", async () => {
  const eggs = (await fast("两个鸡蛋", "breakfast", today))!.foods;
  const hit = await reconcile(
    eggs,
    [
      {
        name: "鸡蛋",
        id: "test",
        aliases: [],
        source: "label",
        category: "food",
        basis: {
          amount: 1,
          unit: "个",
          nutrition: { ...emptyNutrition, kcal: 60 },
        },
      },
    ],
    [],
  );
  assert.equal(total(hit.foods), 120);
  assert.equal(hit.matched, true);
});

import { metricFood } from "../src/lib/lab";
import { nextAmount } from "../src/lib/journal";
test("克重编辑按原始基准换算，份量和毫升有据可查", async () => {
  const items = (await fast("一个鸡腿，半碗米饭", "lunch", today))!.foods.map(
    metricFood,
  );
  assert.deepEqual(
    items.map((f) => [f.amount, f.unit]),
    [
      [100, "g"],
      [75, "g"],
    ],
  );
  const rice = nextAmount(nextAmount(items[1], 117), 150);
  assert.equal(rice.nutrition.kcal, 225);
  assert.equal(rice.nutrition.carbs, 42.3);
  const milk = metricFood({
    ...items[0],
    unit: "盒",
    amount: 2,
    basis: {
      amount: 100,
      unit: "mL",
      portion: { unit: "盒", size: 250 },
      nutrition: emptyNutrition,
    },
  });
  assert.equal(milk.amount, 500);
  assert.equal(milk.unit, "mL");
});

test("按盒或毫升保留容量，只有容量标签时不套用克重", async () => {
  const product = {
    id: "milk",
    category: "drink" as const,
    source: "label" as const,
    name: "纯牛奶",
    aliases: [],
    basis: {
      amount: 100,
      unit: "mL" as const,
      portion: { unit: "盒" as const, size: 250 },
      nutrition: { ...emptyNutrition, kcal: 60, protein: 3 },
    },
  };
  for (const text of ["一盒纯牛奶", "250ml纯牛奶"]) {
    const f = metricFood(
      (await fast(text, "breakfast", { ...today, products: [product] }))!
        .foods[0],
    );
    assert.equal(f.unit, "mL");
    assert.equal(f.amount, 250);
    assert.equal(f.basis?.unit, "mL");
    assert.equal(nextAmount(f, 200).nutrition.kcal, 120);
    assert.equal(nextAmount(f, 200).nutrition.protein, 6);
    assert.equal(product.basis.unit, "mL");
  }
  const mismatch = await fast("纯牛奶250克", "breakfast", { ...today, products: [product] });
  assert.deepEqual(mismatch?.foods, []);
  assert.match(mismatch!.reply, /mL/);
  assert.equal(product.basis.unit, "mL");
  assert.equal(await fast("牛奶250g", "breakfast", today), undefined);
  for (const text of ["一杯美式", "一瓶矿泉水", "牛奶250mL", "牛奶"]) {
    const food = metricFood((await fast(text, "breakfast", today))!.foods[0]);
    assert.equal(food.unit, "mL");
    assert.equal(food.basis?.unit, "mL");
    assert.equal(food.amount, text.includes("瓶") ? 500 : 250);
  }
});

test("固定菜名后文补克重时传完整句，明确克重仍本地换算", async () => {
  const view = { ...today, dishes: [{ name: "香煎鱼", fixed: { ...emptyNutrition, kcal: 150 } }] };
  assert.equal(await fast("晚餐又吃了香煎鱼，这次180克，做法一样", "dinner", view), undefined);
  assert.equal(await fast("香煎鱼，今天做法不同", "dinner", view), undefined);
  assert.equal(total((await fast("香煎鱼180克", "dinner", view))!.foods), 270);
  assert.match((await fast("香煎鱼", "dinner", view))!.reply, /份量/);
});

test("有习惯时单发一盒牛奶也优先使用别名对应的 200 mL 标签", async () => {
  const result = await fast("一盒牛奶", "breakfast", { ...today, habits: ["少盐"], products: [{
    id: "milk", category: "drink", source: "label", name: "暮悠脱脂纯牛奶", aliases: ["牛奶"],
    basis: { amount: 100, unit: "mL", portion: { unit: "盒", size: 200 },
      nutrition: { ...emptyNutrition, kcal: 33.2, protein: 3.2, sodiumMg: 50 } },
  }] });
  const milk = metricFood(result!.foods[0]);
  assert.deepEqual([milk.amount, milk.unit, milk.nutrition.kcal, milk.nutrition.protein, milk.nutrition.sodiumMg], [200,"mL",66.4,6.4,100]);
  assert.match(result!.reply, /200 mL/);
});
