import test from "node:test";
import assert from "node:assert/strict";
import { dateAnswer, draftDate, mealDate, localDay } from "../src/lib/meal-date";
import { inferMeal } from "../src/lib/lab";

test("补记按设备日期跨年、闰日和上周", () => {
  assert.equal(localDay(new Date(2026, 0, 1, 0, 1)), "2026-01-01");
  assert.deepEqual(mealDate("补记昨天午餐一碗米饭","2026-01-01"), {day:"2025-12-31",text:"午餐一碗米饭"});
  assert.equal(mealDate("前天","2024-03-02").day,"2024-02-29");
  assert.equal(mealDate("上周日","2026-12-16").day,"2026-12-13");
  assert.equal(mealDate("12月14日早餐","2026-12-16").day,"2026-12-14");
  assert.equal(mealDate("2025-11-02","2026-12-16").day,"2025-11-02");
  assert.equal(inferMeal(mealDate("昨晚7点吃鸡腿").text,[],7),"dinner");
});
test("元旦补记能识别去年的日期并保留半碗米饭的分数", () => {
  const today = "2027-01-01";
  const text = "午餐吃了1/2碗米饭";
  assert.deepEqual(mealDate("补记12/31" + text, today), { day: "2026-12-31", text });
  assert.deepEqual(mealDate(text, today), { day: undefined, text });
});
test("不要把复制、分数、无效日期或多日混记当补记", () => {
  assert.equal(mealDate("和昨天一样").day,undefined);
  assert.equal(mealDate("1/2碗米饭").day,undefined);
  for(const input of ["昨天米饭，今天鸡腿","明天早餐","2月30日午餐"])
    assert.throws(()=>mealDate(input,"2026-12-16"));
});

import { anchorMeals, mealBreakdown, mealSections } from "../src/lib/meal-date";
test("未吃早餐、午餐原文、晚餐图片、两次额外加餐按来源分段",()=>{
  const sections=mealSections("今天没吃早饭，中午吃了青椒炒肉和米饭。晚餐吃了如图，吃完饭又吃了一个香蕉。健完身之后又喝了30g蛋白粉");
  assert.deepEqual(sections.map(s=>[s.meal,s.skipped,s.photo]),[
    ["breakfast",true,false],["lunch",false,false],["dinner",false,true],["snack",false,false],["snack",false,false]
  ]);
  const items=["青椒炒肉","米饭","米饭","香蕉","蛋白粉"].map(name=>({name,meal:"snack" as const}));
  anchorMeals(sections,items);
  assert.equal(items[0].meal,"lunch");
  assert.match(mealBreakdown(sections,[{name:"青椒炒肉",mealHint:"lunch"},{name:"米饭",mealHint:"dinner"}]),/早餐：没吃\n午餐：吃了青椒炒肉和米饭\n晚餐：图片 · 米饭/);
  assert.match(mealBreakdown(mealSections("午饭吃面，晚餐如图"),[]),/早餐：未提及/);
});

test("凌晨未写日期要先选，明确日期跳过，补充时保留原选择",()=>{
  const today="2027-01-01", yesterday="2026-12-31";
  assert.equal(draftDate(today,0),"");
  assert.equal(draftDate(today,1),"");
  assert.equal(draftDate(today,2),today);
  assert.equal(draftDate(today,23),today);
  assert.equal(draftDate(today,1,today),today);
  assert.equal(draftDate(today,1,undefined,yesterday),yesterday);
  assert.equal(draftDate(today,2,undefined,""),"");
  assert.equal(draftDate(today,1,yesterday,today),yesterday);
  for (const text of ["昨天","昨天吃的","这是昨天吃的","我说这个加餐是昨天吃的","这是昨天晚上加餐的","昨晚"]) {
    assert.ok(dateAnswer(text));
    assert.equal(mealDate(text,today).day,yesterday);
  }
  for (const text of ["昨天吃了什么","昨天吃了一个鸡蛋","跟昨天一样","今天吃了多少？"])
    assert.equal(dateAnswer(text),false);
});

test("分摊区间和单价保留，真正的日期仍须核验",()=>{
  const today="2026-12-28";
  for(const text of ["按总量的1/6~1/5估算","麻辣香锅 15.6/500g","按15/50克","吃了1/3"]) {
    assert.deepEqual(mealDate(text,today),{day:undefined,text});
  }
  assert.equal(mealDate("12/27午餐吃了1/3",today).day,"2026-12-27");
  assert.throws(()=>mealDate("1/6早餐和1/5午餐",today));
});
