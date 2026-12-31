import { beijingDate, offsetDay } from "../src/lib/journal";
import { test, expect, type Page } from "@playwright/test";

const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
const energy = (page: Page) => page.locator(".energy-value strong");
const sheet = (page: Page) => page.getByRole("dialog");
async function login(page: Page, id: number) {
  await page.goto("/");
  await page.getByLabel("邀请码").fill("daybites-local-test-only-" + id);
  await button(page, "进入食迹").click();
  await expect(page.getByText("餐次记录")).toBeVisible();
  await expect(page.locator(".macros .metric-title")).toHaveText(["碳水", "蛋白质", "脂肪"]);
  expect((await (await page.request.get("/api/ledger")).json()).analysisEnabled).toBe(false);
}
async function quick(page: Page, text: string, meal = "午餐") {
  await button(page, "记录" + meal).click();
  await page.getByLabel("记录内容").fill(text);
  await button(page, "记入账本").click();
}
async function fits(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  if (await sheet(page).count()) expect(await sheet(page).evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
}

test("修改、重复吃、选择同名记录、零热量饮品和账号隔离", async ({ page }) => {
  await login(page, 0);
  await quick(page, "米饭100g");
  await expect(energy(page)).toHaveText("150");
  await quick(page, "米饭改成105g", "晚餐");
  await expect(energy(page)).toHaveText("158");
  await quick(page, "我又吃了100g米饭");
  await expect(energy(page)).toHaveText("308");
  await quick(page, "米饭改成80g");
  await sheet(page).getByRole("button", { name: /105 g → 80 g/ }).click();
  await expect(energy(page)).toHaveText("270");
  await quick(page, "一瓶白水", "加餐");
  await expect(page.locator(".meal").filter({ hasText: "饮用水" }).locator(".meal-kcal")).toHaveText("0 kcal");
  await expect(page.locator(".meal-foods").filter({ hasText: "饮用水" })).not.toContainText("kcal");
  await button(page, "查看结算").click();
  await expect(sheet(page)).not.toContainText("部分数据缺失");
  await expect(sheet(page).locator("thead th")).toHaveCount(6);
  await expect(sheet(page).locator("tfoot")).toContainText("270");
  await fits(page);
  await button(page, "关闭").click();
  await page.reload();
  await expect(energy(page)).toHaveText("270");
  await button(page, "我的账户").click();
  await button(page, "退出登录").click();
  await expect(page.getByLabel("邀请码")).toBeVisible();
  await login(page, 1);
  await expect(energy(page)).toHaveText("0");
});

test("试算调整后确认、移动餐次、删除、目标和昨天结算", async ({ page }) => {
  await login(page, 2);
  await quick(page, "如果我吃米饭100g");
  await expect(button(page, "确认入账")).toBeVisible();
  await expect(energy(page)).toHaveText("0");
  await button(page, "编辑熟米饭").click();
  await sheet(page).getByLabel("实际吃下").fill("120");
  await button(page, "保存修改").click();
  await expect(page.locator(".trial")).toContainText("180 kcal");
  await button(page, "确认入账").click();
  await expect(energy(page)).toHaveText("180");
  await button(page, "午餐详情").click();
  await button(page, "编辑熟米饭").click();
  await button(page, "早餐").click();
  await button(page, "保存修改").click();
  await expect(page.locator(".meal").filter({ has: button(page, "早餐详情") }).locator(".meal-foods")).toContainText("熟米饭");
  await button(page, "早餐详情").click();
  await button(page, "删除熟米饭").click();
  await button(page, "确认删除").click();
  await expect(sheet(page)).toHaveAccessibleName("早餐详情");
  await expect(sheet(page)).toContainText("这餐还没有记录");
  await button(page, "关闭").click();
  await expect(energy(page)).toHaveText("0");
  await button(page, "目标").click();
  await expect(sheet(page).getByRole("spinbutton")).toHaveCount(4);
  await sheet(page).getByLabel("热量").fill("2000");
  await button(page, "保存目标").click();
  await expect(page.locator(".energy-goal")).toContainText("2,000");
  await button(page, "历史").click();
  await button(page, "昨天").click();
  await expect(page.locator("h1")).toHaveText("昨天");
  await button(page, "早餐详情").click();
  await button(page, "标为未吃").click();
  await expect(button(page, "早餐详情")).toContainText("未吃");
  await quick(page, "大杯美式");
  await expect(energy(page)).toHaveText("5");
  await quick(page, "结算今天");
  await expect(sheet(page).locator("tfoot")).toContainText("今日累计");
  await expect(energy(page)).toHaveText("0");
  await button(page, "关闭").click();
  await quick(page, "结算昨天");
  await expect(sheet(page)).toContainText("未吃");
  await expect(energy(page)).toHaveText("5");
});

test("窄屏手动按标签换算，照片压缩、失败保留草稿", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 684 });
  await login(page, 3);
  await fits(page);
  await button(page, "记录早餐").click();
  await page.getByLabel("记录内容").fill("酸奶");
  await page.getByLabel("添加照片").setInputFiles("public/icon-512.png");
  await expect(page.getByAltText("所选照片预览")).toBeVisible();
  let jpeg = false;
  await page.route("**/api/analyze", route => {
    if (route.request().method() !== "POST") return route.continue();
    jpeg = route.request().postDataBuffer()?.includes(Buffer.from("image/jpeg")) ?? false;
    return route.continue();
  });
  await button(page, "记入账本").click();
  await expect(sheet(page).getByRole("alert")).toContainText("未开启");
  expect(jpeg).toBe(true);
  await expect(page.getByLabel("记录内容")).toHaveValue("酸奶");
  await button(page, "手动录入").click();
  await fits(page);
  await page.getByLabel("食物名称").fill("酸奶");
  await sheet(page).getByLabel("实际吃下").fill("150");
  await page.getByLabel("按营养标签换算").check();
  await expect(sheet(page).locator(".nutrition-fields input")).toHaveCount(6);
  await sheet(page).getByLabel("热量").fill("80");
  await sheet(page).getByLabel("脂肪").fill("0");
  await button(page, "保存记录").click();
  await expect(energy(page)).toHaveText("120");
  await expect(page.locator(".protein .metric-value")).toContainText("未知");
  await expect(page.locator(".fat .metric-value")).toContainText("0 g");
  await button(page, "早餐详情").click();
  await expect(sheet(page)).toContainText("标签每 100 g");
  await expect(sheet(page).locator("thead th")).toHaveCount(5);
  await expect(sheet(page)).not.toContainText("钠");
  await fits(page);
});

test("同餐补图携带餐前照，只替换当前记录，餐后清除缓存", async ({ page }) => {
  await login(page, 4);
  let calls = 0;
  const seen: number[] = [];
  await page.route("**/api/analyze", async route => {
    const raw = route.request().postDataBuffer()!.toString("latin1");
    seen.push(raw.match(/name="photos"/g)?.length ?? 0);
    const { entries } = await (await page.request.get("/api/ledger")).json();
    const amount = ++calls === 1 ? 120 : 80;
    const food = { name: "米饭", amount, weight: "cooked", unit: "g", category: "food", source: "estimate",
      nutrition: { kcal: amount * 1.5, carbs: null, protein: null, fat: null }, note: "测试", explicitAmount: false };
    await route.fulfill({ json: { meal: "lunch", roles: calls === 1 ? ["before"] : ["before", "after"], proposal: { kind: "save", status: "recorded",
      changes: [{ entryId: entries[0]?.id ?? null, food }] } } });
  });
  await button(page, "记录午餐").click();
  await page.getByLabel("添加照片").setInputFiles("public/icon-512.png");
  await button(page, "记入账本").click();
  await expect(energy(page)).toHaveText("180");
  await button(page, "午餐详情").click();
  await button(page, "补图或更正").click();
  await expect(page.getByAltText("所选照片预览")).toHaveCount(1);
  await page.getByLabel("添加照片").setInputFiles("public/icon-180.png");
  await expect(page.getByAltText("所选照片预览")).toHaveCount(2);
  await button(page, "更新这餐").click();
  await expect(energy(page)).toHaveText("120");
  expect(seen).toEqual([1, 2]);
  await button(page, "午餐详情").click();
  await button(page, "补图或更正").click();
  await expect(page.getByAltText("所选照片预览")).toHaveCount(0);
});

test("服务器写入成功但响应丢失，原样重试不重复分析或入账", async ({ page }) => {
  await login(page, 5);
  const ids: string[] = [];
  let analyses = 0;
  page.on("request", request => { if (request.method() === "POST" && request.url().endsWith("/api/analyze")) analyses++; });
  await page.route("**/api/ledger?*", async route => {
    if (route.request().method() !== "POST") return route.continue();
    ids.push(route.request().postDataJSON().requestId);
    if (ids.length === 1) {
      await route.fetch();
      return route.abort("failed");
    }
    return route.continue();
  });
  await quick(page, "米饭100g");
  await expect(sheet(page).getByRole("alert")).toContainText("连接中断");
  await button(page, "记入账本").click();
  await expect(energy(page)).toHaveText("150");
  expect(analyses).toBe(1);
  expect(ids).toHaveLength(2);
  expect(ids[0]).toBe(ids[1]);
});

test("未登录、来源不符、无效邀请码与网页应用清单", async ({ request, baseURL }) => {
  expect((await request.get("/api/ledger")).status()).toBe(401);
  expect((await request.post("/api/ledger", { headers: { Origin: "https://wrong.example" }, data: {} })).status()).toBe(403);
  expect((await request.post("/api/session", { headers: { Origin: baseURL! }, data: { code: "invalid" } })).status()).toBe(401);
  const manifest = await (await request.get("/manifest.webmanifest")).json();
  expect(manifest.short_name).toBe("食迹");
  expect(manifest.display).toBe("standalone");
  for (const { src } of manifest.icons) expect((await request.get(src)).headers()["content-type"]).toBe("image/png");
});

test("历史直接打开月历，日期选择显示食物热量，试算不入账、0 千卡单列", async ({ page }) => {
  await login(page, 6);
  const today = beijingDate();
  const first = today.slice(0, 7) + "-01";
  const yesterday = offsetDay(today, -1);
  await quick(page, "米饭100g");
  await expect(energy(page)).toHaveText("150");
  await quick(page, "如果我吃米饭200g");
  await expect(button(page, "确认入账")).toBeVisible();
  await button(page, "前一天").click();
  await expect(page.locator("h1")).toHaveText("昨天");
  await quick(page, "一瓶白水");
  await expect(page.locator(".meal").filter({ hasText: "饮用水" }).locator(".meal-kcal")).toHaveText("0 kcal");
  await expect(page.locator(".meal-foods").filter({ hasText: "饮用水" })).not.toContainText("kcal");
  await button(page, "今日").click();
  await expect(energy(page)).toHaveText("150");
  await button(page, "历史").click();
  await expect(page.locator("h1")).toHaveText("饮食日历");
  await expect(sheet(page)).toHaveCount(0);
  await expect(button(page, today).locator("small")).toHaveText("150");
  await expect(page.locator(".history-day .food-line")).toHaveCount(1);
  await expect(page.locator(".history-day")).toContainText("熟米饭");
  await expect(page.locator(".history-day .food-line")).toContainText("150 kcal");
  if (first === today) await button(page, "上个月").click();
  await expect(button(page, yesterday).locator("small")).toHaveText("0");
  await button(page, yesterday).click();
  await expect(page.locator(".history-day .food-line")).toContainText("饮用水");
  await expect(page.locator(".history-day .food-line")).toContainText("0 kcal");
  await button(page, "上个月").click();
  await expect(button(page, yesterday)).toHaveCount(0);
  await expect(page.locator(".history-empty")).toBeVisible();
  await button(page, "下个月").click();
  await expect(button(page, yesterday).locator("small")).toHaveText("0");
  await page.setViewportSize({ width: 320, height: 680 });
  await fits(page);
  await button(page, yesterday).click();
  await button(page, "查看当天账本").click();
  await expect(page.locator("h1")).toHaveText("昨天");
  expect((await page.request.get("/api/history?month=2026-14")).status()).toBe(400);
});

test("一个图片入口可多选、补选、移除，文字与多张图片使用同一个分析请求", async ({ page }) => {
  await login(page, 7);
  await button(page, "记录晚餐").click();
  const picker = page.getByLabel("添加照片");
  await expect(page.locator('input[type="file"]')).toHaveCount(1);
  await picker.setInputFiles(["public/icon-512.png", "public/icon-192.png"]);
  await expect(page.getByAltText("所选照片预览")).toHaveCount(2);
  await picker.setInputFiles("public/icon-180.png");
  await expect(page.getByAltText("所选照片预览")).toHaveCount(3);
  await button(page, "移除图片 2").click();
  await expect(page.getByAltText("所选照片预览")).toHaveCount(2);
  await page.getByLabel("记录内容").fill("图一是剩下的，米饭实际吃了100克");
  let raw = "";
  await page.route("**/api/analyze", route => {
    if (route.request().method() !== "POST") return route.continue();
    raw = route.request().postDataBuffer()!.toString("utf8");
    return route.continue();
  });
  await button(page, "记入账本").click();
  await expect(sheet(page).getByRole("alert")).toContainText("未开启");
  expect(raw.match(/name="photos"/g)).toHaveLength(2);
  expect(raw).toContain("米饭实际吃了100克");
  expect(raw).not.toMatch(/name="(before|after|label)"/);
  await expect(page.getByAltText("所选照片预览")).toHaveCount(2);
  await fits(page);
});

test("个人食品库支持按颗记、别名查询、跨日复用和移除，保留原记录", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 680 });
  await login(page, 8);
  async function library() {
    await button(page, "我的账户").click();
    await button(page, "我的食品库").click();
  }
  await library();
  await button(page, "添加食品").click();
  await page.getByLabel("食品名称").fill("测试牌软糖");
  await page.getByLabel("常用叫法").fill("测试糖果，测试牌");
  await sheet(page).getByLabel("热量").fill("400");
  await page.getByLabel("计数单位").selectOption("颗");
  await page.getByLabel("每份含多少").fill("5");
  await fits(page);
  await button(page, "保存到食品库").click();
  await expect(sheet(page)).toHaveCount(0);
  await expect(energy(page)).toHaveText("0");
  await page.reload();
  await button(page, "前一天").click();
  await expect(page.locator("h1")).toHaveText("昨天");
  await quick(page, "四个测试糖果");
  await expect(energy(page)).toHaveText("80");
  await button(page, "午餐详情").click();
  await expect(sheet(page)).toContainText("4 颗");
  await expect(sheet(page)).toContainText("食品库 · 营养标签");
  await expect(sheet(page)).toContainText("20 g");
  await fits(page);
  await button(page, "关闭").click();
  await library();
  await page.getByLabel("搜索食品库").fill("测试糖果");
  await expect(sheet(page)).toContainText("测试牌软糖");
  await expect(sheet(page).locator(".nutrition-row div")).toHaveCount(4);
  await button(page, "移除测试牌软糖").click();
  await button(page, "确认移除").click();
  await expect(sheet(page)).toHaveCount(0);
  await page.reload();
  await button(page, "前一天").click();
  await expect(energy(page)).toHaveText("80");
  await library();
  await expect(sheet(page)).toContainText("共 0 种食品");
});

test("紧凑餐表可切换依据，修改后分析和小计同步刷新", async ({ page }) => {
  await login(page, 9);
  await quick(page, "米饭100g");
  await expect(energy(page)).toHaveText("150");
  await quick(page, "大杯美式");
  await expect(energy(page)).toHaveText("155");
  await button(page, "午餐详情").click();
  await expect(sheet(page).getByRole("table")).toContainText("本餐合计155");
  await expect(page.locator(".meal-insight")).toContainText("96.8%");
  await button(page, "查看熟米饭依据").click();
  await expect(page.locator(".meal-evidence")).toContainText("按无盐白米饭");
  await fits(page);
  await button(page, "编辑熟米饭").click();
  await sheet(page).getByLabel("实际吃下").fill("50");
  await button(page, "保存修改").click();
  await expect(energy(page)).toHaveText("80");
  await button(page, "午餐详情").click();
  await expect(page.locator(".meal-insight")).toContainText("93.8%");
  await page.setViewportSize({ width: 320, height: 680 });
  await fits(page);
});

test("餐卡用顿号串起食物名，份量留在详情，连续删除后停留在餐内", async ({ page }) => {
  await login(page, 10);
  await quick(page, "米饭105g");
  await expect(energy(page)).toHaveText("158");
  await quick(page, "大杯美式");
  await expect(energy(page)).toHaveText("163");
  await quick(page, "一瓶白水");
  const lunch = page.locator(".meal").filter({ has: button(page, "午餐详情") });
  await expect(lunch.locator(".meal-foods")).toHaveText("熟米饭、大杯美式、饮用水");
  await expect(lunch.locator("li")).toHaveCount(0);
  await expect(lunch.locator(".meal-kcal")).toHaveText("163 kcal");
  await expect(lunch.locator("[aria-expanded]")).toHaveCount(0);
  await page.setViewportSize({ width: 320, height: 690 });
  await fits(page);
  await button(page, "午餐详情").click();
  await expect(sheet(page).locator("tbody")).toContainText("105 g");
  await expect(sheet(page).locator("tbody")).toContainText("1 杯");
  await button(page, "查看大杯美式依据").click();
  await button(page, "删除大杯美式").click();
  await button(page, "取消").click();
  await button(page, "删除大杯美式").click();
  await button(page, "确认删除").click();
  await expect(sheet(page)).toHaveAccessibleName("午餐详情");
  await expect(sheet(page).locator("tfoot")).toContainText("本餐合计158");
  await expect(sheet(page)).not.toContainText("大杯美式");
  await button(page, "删除饮用水").click();
  await button(page, "确认删除").click();
  await expect(sheet(page).locator("tbody tr")).toHaveCount(1);
  await fits(page);
  await button(page, "删除整餐").click();
  await expect(sheet(page)).toContainText("午餐的全部 1 项");
  await button(page, "取消").click();
  await expect(sheet(page).locator("tbody tr")).toHaveCount(1);
  await button(page, "删除整餐").click();
  await button(page, "确认删除").click();
  await expect(sheet(page)).toHaveAccessibleName("午餐详情");
  await expect(sheet(page)).toContainText("这餐还没有记录");
  await expect(energy(page)).toHaveText("0");
  await button(page, "关闭").click();
  await expect(energy(page)).toHaveText("0");
});

test("从历史日期删除后保留日历和选定日期，同步更新热量", async ({ page }) => {
  await login(page, 11);
  const yesterday = offsetDay(beijingDate(), -1);
  await button(page, "前一天").click();
  await expect(page.locator("h1")).toHaveText("昨天");
  await quick(page, "米饭105g");
  await expect(energy(page)).toHaveText("158");
  await quick(page, "大杯美式");
  await expect(energy(page)).toHaveText("163");
  await button(page, "历史").click();
  await expect(button(page, yesterday).locator("small")).toHaveText("163");
  await page.locator(".history-meal .food-line").filter({ hasText: "熟米饭" }).click();
  await button(page, "删除熟米饭").click();
  await button(page, "确认删除").click();
  await expect(sheet(page)).toHaveAccessibleName("午餐详情");
  await button(page, "关闭").click();
  await expect(page.locator("h1")).toHaveText("饮食日历");
  await expect(button(page, yesterday)).toHaveAttribute("aria-pressed", "true");
  await expect(button(page, yesterday).locator("small")).toHaveText("5");
  await page.locator(".history-meal .food-line").click();
  await button(page, "删除整餐").click();
  await button(page, "确认删除").click();
  await expect(sheet(page)).toContainText("这餐还没有记录");
  await button(page, "关闭").click();
  await expect(button(page, yesterday).locator("small")).toHaveText("—");
  await expect(page.locator(".history-empty")).toBeVisible();
});

test("手机只查不记，长请求仅上传一次，带上文跟进能回看来源", async ({ page }) => {
  await page.route("**/api/ledger?*", async route => {
    if (route.request().method() !== "GET") return route.continue();
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...await response.json(), analysisEnabled: true, analysisProvider: "deepseek" } });
  });
  await login(page, 12);
  const research = { comparison: "两个规格不同，采用小包装。", sources: [
    { kind: "web", title: "测试牌配料表", detail: "每片 10 g", url: "https://example.com/test" },
  ] };
  let turns = 0;
  let polls = 0;
  await page.route("**/api/analyze", async route => {
    if (route.request().method() === "GET") {
      expect(route.request().headers()["x-daybites-job"]).toBe("demo");
      if (++polls === 1) return route.abort();
      return route.fulfill({ json: { meal: "lunch", proposal: { kind: "answer", text: "每片约40千卡。", research } } });
    }
    expect(route.request().headers().prefer).toBe("respond-async");
    expect(route.request().headers()["x-daybites-provider"]).toBeUndefined();
    const data = route.request().postDataBuffer()!.toString("utf8");
    if (++turns === 1) {
      expect(data).toContain("只查不记");
      return route.fulfill({ status: 202, json: { jobId: "demo" } });
    }
    expect(data).toContain('name="conversation"');
    expect(data).toContain("每片约40千卡。");
    expect(data).toContain("帮我记下两片");
    const food = { name: "测试牌饼干", amount: 2, weight: "unknown", unit: "片", category: "snack", source: "estimate",
      nutrition: { kcal: 80, carbs: null, protein: null, fat: null }, note: "两片", explicitAmount: true, research };
    await route.fulfill({ json: { meal: "lunch", proposal: { kind: "save", status: "recorded", changes: [{ entryId: null, food }] } } });
  });
  await button(page, "记录午餐").click();
  await expect(sheet(page)).toContainText("DeepSeek");
  await page.getByLabel("记录内容").fill("测试牌饼干");
  await button(page, "只查不记").click();
  await button(page, "查询").click();
  await expect(sheet(page)).toContainText("查询结果 · 未入账");
  await expect(sheet(page).getByRole("link")).toHaveAttribute("href", research.sources[0].url);
  expect((await (await page.request.get("/api/ledger")).json()).entries).toHaveLength(0);
  await fits(page);
  await page.getByLabel("记录内容").fill("帮我记下两片");
  await button(page, "继续").click();
  await expect(energy(page)).toHaveText("80");
  await page.reload();
  await button(page, "午餐详情").click();
  await expect(sheet(page)).toContainText(research.comparison);
  await expect(sheet(page).getByRole("link")).toHaveAttribute("href", research.sources[0].url);
  await fits(page);
  expect(turns).toBe(2);
  expect(polls).toBe(2);
});

test("食品库添加食品可上传标签、补说明、失败重试、核对后保存，未记录餐食", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 680 });
  await page.route("**/api/ledger?*", async route => {
    if (route.request().method() !== "GET") return route.continue();
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...await response.json(), analysisEnabled: true, analysisProvider: "deepseek" } });
  });
  await login(page, 13);
  const read = async () => (await page.request.get("/api/ledger")).json();
  let attempts = 0;
  await page.route("**/api/analyze", async route => {
    expect(route.request().headers().prefer).toBe("respond-async");
    expect(route.request().headers()["x-daybites-provider"]).toBeUndefined();
    const body = route.request().postDataBuffer()!.toString("utf8");
    expect(body).toContain('name="mode"\r\n\r\nlabel');
    expect(body).not.toContain('name="meal"');
    expect(body).toContain("每盒250毫升");
    expect(body.match(/name="photos"/g)).toHaveLength(2);
    expect(body).toContain("image/jpeg");
    if (!attempts++) return route.fulfill({ status: 422, json: { error: "没读清营养表，请重试。" } });
    await route.fulfill({ json: { name: "牛奶", aliases: [], source: "label", category: "drink",
      basis: { amount: 100, unit: "mL", nutrition: { kcal: 60, protein: 3.2, carbs: null, fat: 0 },
        portion: { unit: "盒", size: 250, estimated: false } } } });
  });
  await button(page, "我的账户").click();
  await button(page, "我的食品库").click();
  await button(page, "添加食品").click();
  const panel = sheet(page);
  await panel.getByLabel("食品名称").fill("测试纯牛奶");
  await panel.getByLabel("常用叫法").fill("小白盒");
  await panel.getByLabel("热量").fill("12");
  const upload = panel.getByLabel("上传营养表照片");
  await upload.setInputFiles(["public/icon-512.png", "public/icon-180.png"]);
  await expect(panel).toContainText("DeepSeek");
  await expect(panel.getByAltText("所选照片预览")).toHaveCount(2);
  await button(page, "移除图片 1").click();
  await expect(panel.getByAltText("所选照片预览")).toHaveCount(1);
  await upload.setInputFiles("public/icon-512.png");
  await panel.getByLabel("营养表补充说明").fill("每盒250毫升");
  await button(page, "识别并填入").click();
  await expect(panel.getByRole("alert")).toContainText("没读清");
  await expect(panel.getByLabel("热量")).toHaveValue("12");
  await button(page, "识别并填入").click();
  await expect(panel.getByRole("status")).toContainText("请核对");
  await expect(panel.getByLabel("食品名称")).toHaveValue("测试纯牛奶");
  await expect(panel.getByLabel("常用叫法")).toHaveValue("小白盒");
  await expect(panel.getByLabel("热量")).toHaveValue("60");
  await expect(panel.getByLabel("碳水")).toHaveValue("");
  await expect(panel.getByLabel("脂肪")).toHaveValue("0");
  await expect(panel.getByLabel("每份含多少 mL")).toHaveValue("250");
  await expect(panel.getByLabel("计数单位")).toHaveValue("盒");
  await fits(page);
  expect((await read()).products).toHaveLength(0);
  await panel.getByLabel("热量").fill("62");
  await button(page, "保存到食品库").click();
  await expect(sheet(page)).toHaveCount(0);
  const view = await read();
  expect(view.products).toHaveLength(1);
  expect(view.products[0]).toMatchObject({ name: "测试纯牛奶", aliases: ["小白盒"], category: "drink",
    source: "label", basis: { unit: "mL", nutrition: { kcal: 62, protein: 3.2, carbs: null, fat: 0 } } });
  expect(view.entries).toHaveLength(0);
  expect(JSON.stringify(view)).not.toContain("data:image");
  await expect(energy(page)).toHaveText("0");
});

test("删除共享样本须明确确认，取消或关闭不会发送请求", async ({ page }) => {
  await login(page, 0);
  await page.goto("/lab#account");
  await page.getByText("记餐样本共享 · 已关闭", { exact: true }).click();
  await button(page, "同意并开启共享").click();
  const remove = button(page, "关闭并删除我的共享样本");
  await expect(remove).toBeVisible();
  const requests: unknown[] = [];
  page.on("request", request => {
    if (new URL(request.url()).pathname === "/api/contribution")
      requests.push(request.postDataJSON());
  });
  for (const action of ["取消", "关闭", "Escape"]) {
    await remove.click();
    await expect(sheet(page)).toContainText("你的账本会保留");
    await expect(sheet(page)).toContainText("重新开启共享也不会恢复");
    if (action === "Escape") await page.keyboard.press(action);
    else await sheet(page).getByRole("button", { name: action, exact: true }).click();
    await expect(sheet(page)).toHaveCount(0);
    await expect(remove).toBeVisible();
    expect(requests).toEqual([]);
  }
  await remove.click();
  await fits(page);
  await button(page, "确认删除").click();
  await expect(page.getByText("已关闭并删除共享样本，账本不变。")).toBeVisible();
  expect(requests).toEqual([{ enabled: false, wording: false }]);
});

test("账本历史可逐项展开营养，区分零值和未知", async ({ page }) => {
  await login(page, 6);
  await page.route("**/api/ledger?*", async route => {
    const response = await route.fetch();
    const view = await response.json();
    view.entries = [{
      weight: "unknown", category: "food", explicitAmount: false, day: view.day, status: "recorded", meal: "snack", id: "test-food", groupId: "test-group",
      name: "金汤肥牛味泡面", amount: 183, unit: "g", source: "label", note: "按整桶换算",
      nutrition: { kcal: 641.2, carbs: 86.38, protein: 18.48, fat: 0, sodiumMg: 3769.8, fiberG: null },
    }];
    await route.fulfill({ response, json: view });
  });
  await page.setViewportSize({ width: 320, height: 680 });
  await page.goto("/lab#ledger");
  const row = page.locator(".history-food summary").filter({ hasText: "金汤肥牛味泡面" });
  await row.click();
  const facts = page.locator(".history-facts");
  await expect(facts.locator("dt")).toHaveText(["热量", "碳水", "蛋白质", "脂肪", "钠", "膳食纤维"]);
  await expect(facts.locator("dd")).toHaveText(["641 kcal", "86.4 g", "18.5 g", "0 g", "3,769.8 mg", "未知"]);
  await expect(facts).toContainText("按整桶换算");
  await fits(page);
  await row.click();
  await expect(facts).toBeHidden();
});

test("聊天反馈打开表单，网关中断时复用同一反馈编号，不发识别请求", async ({page}) => {
  await login(page, 0);
  await page.goto("/lab#home");
  await page.setViewportSize({width:320,height:680});
  let mealRequests = 0;
  const ids:string[]=[];
  await page.route("**/api/lab", async route => { mealRequests++; await route.abort(); });
  await page.route("**/api/feedback", async route => {
    const data = route.request().postData() ?? "";
    ids.push(data.match(/name="id"\r\n\r\n([^\r]+)/)?.[1] ?? "");
    if (ids.length===1) await route.fulfill({status:503,body:""});
    else await route.continue();
  });
  const input=page.locator(".composer textarea");
  await input.fill("拍的水果没有记上。我要反馈");
  await input.press("Enter");
  await expect(page.getByLabel("反馈内容")).toHaveValue("拍的水果没有记上");
  await fits(page);
  expect(ids).toEqual([]);
  await button(page,"提交反馈").click();
  await expect(page.getByText("反馈已收到，谢谢你！")).toBeVisible();
  expect(ids).toHaveLength(2);
  expect(ids[0]).toBeTruthy();
  expect(ids[0]).toBe(ids[1]);
  expect(mealRequests).toBe(0);
  await button(page,"关闭").click();
  await expect(input).toHaveValue("");
});

test("注册选项晚到时，已显示的登录按钮保持原位", async ({ page }) => {
  const registration = Promise.withResolvers<void>();
  await page.route("**/api/registration", async route => {
    await registration.promise;
    await route.continue();
  });
  await page.goto("/", { waitUntil: "domcontentloaded" });
  const login = button(page, "进入食迹");
  await expect(login).toBeVisible();
  const before = await login.boundingBox();
  registration.resolve();
  await expect(page.getByRole("link", { name: "申请使用食迹官方版" })).toBeVisible();
  expect(await login.boundingBox()).toEqual(before);
});

test("关闭申请时展示独立站点说明，策略请求失败可以重试", async ({ page }) => {
  await page.route("**/api/registration", route => route.fulfill({ status: 503 }), { times: 1 });
  await page.goto("/?apply=1");
  await button(page, "注册状态读取失败，点击重试").click();
  await expect(page.getByText(/官方站与本站独立/)).toBeVisible();
  await expect(sheet(page)).toHaveCount(0);
  await expect(button(page, "申请本站账号")).toHaveCount(0);
  const link = page.getByRole("link", { name: "申请使用食迹官方版" });
  await expect(link).toHaveAttribute("href", "https://daybites.rzhou.dpdns.org/?apply=1");
  await expect(link).toHaveAttribute("target", "_blank");
  await expect(link).toHaveAttribute("rel", "noopener noreferrer");
  await fits(page);
  expect((await page.request.post("/api/applications", {data:{}, headers:{origin:new URL(page.url()).origin}})).status()).toBe(403);
});

test("管理员自建模型配置、跨服务商换密钥防护、隐私提示和停用", async ({ page }) => {
  await login(page, 18);
  await page.setViewportSize({ width: 320, height: 680 });
  await page.goto("/lab#account");
  const configure = button(page, "配置我的模型");
  const model = page.getByLabel("模型名称", { exact: true });
  const key = page.getByLabel("API Key", { exact: true });
  const service = page.getByRole("combobox", { name: "服务商" });
  const secret = "fake-local-model-fixture";
  const url = "/api/site-model";
  try {
    await expect(configure).toContainText("暂未启用智能识别");
    await configure.click();
    await expect(key).toHaveAttribute("type", "password");
    await expect(key).toBeDisabled();
    await expect(service).toHaveValue("");
    await expect(service.locator("option")).toHaveText(["请选择服务商", "OpenAI", "DeepSeek"]);
    await service.selectOption("deepseek");
    await key.fill(secret);
    await service.selectOption("openai");
    await expect(key).toHaveValue("");
    await model.fill("invalid model");
    await key.fill(secret);
    await button(page, "保存并启用").click();
    await expect(sheet(page).getByRole("alert")).toContainText("模型名");
    await model.fill("test-model-1");
    await fits(page);
    const response = page.waitForResponse(r => r.url().endsWith(url) && r.request().method() === "PUT");
    await button(page, "保存并启用").click();
    const saved = await response;
    expect(saved.ok()).toBeTruthy();
    expect(await saved.text()).not.toContain(secret);
    await expect(configure).toContainText("OpenAI · test-model-1");
    expect((await (await page.request.get("/api/session")).json()).account.modelProvider).toBe("openai");
    await page.reload();
    await expect(configure).toContainText("OpenAI · test-model-1");
    expect(await page.content()).not.toContain(secret);
    await button(page, "隐私协议").click();
    await expect(page.getByRole("dialog", {name:"隐私协议"})).toContainText("本站当前使用 OpenAI");
    await button(page, "关闭").click();
    const uploads: string[] = [];
    await page.route(/\/api\/(lab|v2\/turns)$/, route => {
      uploads.push(route.request().method());
      return route.abort();
    });
    await page.getByRole("navigation").getByText("主页",{exact:true}).click();
    await page.getByLabel("选择图片").setInputFiles("public/guides/meal-example.png");
    await expect(button(page,"发送")).toBeEnabled();
    await expect(button(page,"移除照片")).toBeVisible();
    await page.getByRole("navigation").getByText("我的",{exact:true}).click();
    await configure.click();
    await expect(key).toHaveValue("");
    await expect(model).toHaveValue("test-model-1");
    await fits(page);
    page.once("dialog", dialog => dialog.accept());
    await button(page, "清除配置并关闭识别").click();
    await expect(configure).toContainText("暂未启用智能识别");
    expect((await (await page.request.get(url)).json()).source).toBe("none");
    await page.getByRole("navigation").getByText("主页",{exact:true}).click();
    await expect(button(page, "添加图片")).toBeDisabled();
    await expect(button(page, "移除照片")).toHaveCount(0);
    await page.getByLabel("记餐输入框").evaluate(el => {
      const data = new DataTransfer();
      data.items.add(new File(["unused"], "meal.png", {type:"image/png"}));
      const event = new Event("paste",{bubbles:true,cancelable:true});
      Object.defineProperty(event,"clipboardData",{value:data});
      el.dispatchEvent(event);
    });
    await expect(page.locator(".stream").getByRole("alert")).toContainText("尚未启用图片识别");
    await page.reload();
    await expect(page.getByLabel("记餐输入框")).toBeEnabled();
    await expect(button(page, "添加图片")).toBeDisabled();
    await expect(page.locator("#photo-notice")).toHaveCount(0);
    await page.locator(".bite").evaluate(el => {
      const data = new DataTransfer();
      data.items.add(new File(["unused"], "meal.png", {type:"image/png"}));
      const event = new Event("drop",{bubbles:true,cancelable:true});
      Object.defineProperty(event,"dataTransfer",{value:data});
      el.dispatchEvent(event);
    });
    await expect(page.locator(".stream").getByRole("alert")).toContainText("尚未启用图片识别");
    await expect(button(page, "查热量 · 手动记")).toBeEnabled();
    expect(uploads).toEqual([]);
  } finally {
    await page.request.delete(url, { headers: { origin: new URL(page.url()).origin } });
  }
});

test("原有站点保留旧模型选项，隐私说明只展示实际启用的语音服务", async ({ page }) => {
  await login(page, 18);
  let voiceProviders: string[] | undefined = ["glm"];
  await page.route("**/api/session", async route => {
    const response = await route.fetch();
    const { account } = await response.json();
    await route.fulfill({ response, json: { account: { ...account, modelProvider: "paratera", voiceProviders } } });
  });
  await page.route("**/api/site-model", route => route.fulfill({
    json: {
      source: "saved", provider: "paratera", model: "existing", enabled: true,
      availableProviders: ["openai", "deepseek", "paratera"], voiceProviders,
    },
  }));
  await page.goto("/lab#account");
  await button(page, "配置我的模型").click();
  const options = page.getByRole("combobox", { name: "服务商" });
  await expect(options).toHaveValue("paratera");
  await expect(options.locator("option")).toHaveCount(4);
  await expect(page.getByLabel("API Key", { exact: true })).toHaveValue("");
  await button(page, "关闭").click();
  await button(page, "隐私协议").click();
  await expect(sheet(page)).toContainText("并行智算云 GLM");
  await expect(sheet(page)).not.toContainText("腾讯云");

  voiceProviders = ["tencent", "glm"];
  await page.reload();
  await button(page, "隐私协议").click();
  await expect(sheet(page)).toContainText("交给 腾讯云一句话识别 转写");
  await expect(sheet(page)).toContainText("当月额度用完后改由 并行智算云 GLM");

  voiceProviders = undefined;
  await page.reload();
  await button(page, "隐私协议").click();
  await expect(sheet(page)).toContainText("腾讯云一句话识别 或 并行智算云 GLM");
  await expect(sheet(page)).not.toContainText("首选服务");
});

test("服务器环境已指定模型时，设置页只读", async ({ page }) => {
  await login(page, 18);
  await page.route("**/api/site-model", route => route.fulfill({
    json: { source: "environment", provider: "deepseek", model: "locked", enabled: true },
  }));
  await page.goto("/lab#account");
  await button(page, "配置我的模型").click();
  await expect(sheet(page)).toContainText("服务器环境变量");
  await expect(page.getByLabel("API Key")).toHaveCount(0);
  await expect(button(page, "保存并启用")).toHaveCount(0);
  await expect(button(page, "清除配置并关闭识别")).toHaveCount(0);
});

test("密钥不可读时，须先重新指定服务商", async ({ page }) => {
  await login(page, 18);
  await page.route("**/api/site-model", route => route.fulfill({
    json: { source: "saved", provider: null, model: "", enabled: false },
  }));
  await page.goto("/lab#account");
  await button(page, "配置我的模型").click();
  await expect(sheet(page)).toContainText("已保存的密钥无法读取");
  const key = page.getByLabel("API Key", { exact: true });
  await expect(key).toBeDisabled();
  await expect(button(page, "保存并启用")).toBeDisabled();
  await page.getByRole("combobox", {name:"服务商"}).selectOption("deepseek");
  await expect(key).toBeEnabled();
});
