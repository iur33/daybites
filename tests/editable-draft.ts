import { expect, test, type Page } from "@playwright/test";
import { versionHeader } from "../src/client/task-api";
import { localDay } from "../src/lib/meal-date";

const by = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
const input = (page: Page) => page.getByLabel("记餐输入框");
const ticket = (page: Page) => page.locator(".bite > .ticket");
const confirm = (page: Page) => ticket(page).locator(".confirm");
const dialog = (page: Page) => page.getByRole("dialog");
const rows = (page: Page) => ticket(page).locator(".draft-items .item");

async function choosePhoto(page: Page, count = 1) {
  const buffer = await page.screenshot({type:"jpeg", clip:{ x:8, y:8, width:50, height:50 }});
  await page.getByLabel("选择图片").setInputFiles(
    Array.from({length:count}, (_, i) => ({ name:"meal"+i+".jpg", mimeType:"image/jpeg", buffer })),
  );
  await expect(page.getByLabel("移除照片").first()).toBeVisible();
}

async function revealRow(page: Page, index: number) {
  const details = rows(page).nth(index).locator(".basis");
  if (await details.getAttribute("open") === null) await details.locator("summary").click();
}

function uploads(page: Page) {
  const bodies: string[] = [];
  page.on("request", request => {
    if (request.method() === "POST" && new URL(request.url()).pathname === "/api/v2/turns")
      bodies.push(request.postDataBuffer()?.toString("utf8") ?? "");
  });
  return bodies;
}

// Network events may omit multipart file bodies. Inspect only names and counts
// at the browser's actual fetch boundary, without reading the fixture bytes.
async function watchPhotos(page: Page) {
  await page.evaluate(() => {
    const send = window.fetch;
    window.fetch = async (url, init) => {
      if (init?.body instanceof FormData && init.body.has("photo")) {
        const form = init.body;
        document.body.dataset.selectedBatch = JSON.stringify({
          photos: form.getAll("photo").length, text: form.get("text"), ask: form.get("ask"),
          newMeal: form.get("newMeal"), previous: form.has("taskId"),
          draft: form.get("draft"), history: form.has("recent"),
        });
      }
      return send(url, init);
    };
  });
}

// Keep the fixture day and both browser tabs aligned even if CI crosses midnight.
// Fix only the wall clock. Debounce, timeout and cancellation timers stay live.
const testDate = new Date();
function at(hour: number, offset = 0) {
  const when = new Date(testDate);
  when.setDate(when.getDate() + offset);
  when.setHours(hour, 30, 0, 0);
  return when;
}

async function begin(page: Page, id: number, width: number, time = at(12)) {
  await page.clock.setFixedTime(time);
  await page.setViewportSize({ width, height: width > 700 ? 900 : 760 });
  await page.goto("/");
  await page.getByLabel("邀请码").fill("daybites-local-test-only-" + id);
  await by(page, "进入食迹").click();
  await expect(input(page)).toBeEnabled();
}

async function entries(page: Page, day = localDay(testDate)) {
  return (await (await page.request.get("/api/ledger?day=" + day)).json()).entries;
}

async function fits(page: Page) {
  for (const item of [page.locator(".dock"), ticket(page), dialog(page)]) {
    if (await item.count()) expect(await item.evaluate(el => {
      const rect = el.getBoundingClientRect();
      return el.scrollWidth <= el.clientWidth + 1 && rect.left >= -1 &&
        rect.right <= innerWidth + 1 && rect.bottom <= innerHeight + 1;
    })).toBeTruthy();
  }
}

test("离线草稿 · 从查库到加油扣骨，撤销、刷新、重置和确认", async ({ page }) => {
  await begin(page, 19, 320);
  const calls: string[] = [];
  page.on("request", r => {
    const url = new URL(r.url());
    if (r.method() === "POST" && ["/api/lab", "/api/v2/turns"].includes(url.pathname)) calls.push(url.pathname);
  });
  await by(page,"查热量 · 手动记").click();
  await by(page,"烤鸡腿").click();
  const hits = dialog(page).locator(".food-hit");
  await expect(hits).toHaveCount(2);
  await expect(hits.first()).toContainText("184 kcal");
  await fits(page);
  await hits.first().click();
  await dialog(page).getByLabel("食物总重 (g)").fill("180");
  await dialog(page).getByLabel("骨头或剩余 (g)").fill("180");
  await expect(by(page,"使用这份营养")).toBeDisabled();
  await dialog(page).getByLabel("骨头或剩余 (g)").fill("50");
  await dialog(page).getByText("额外吃下的油和调料").click();
  await dialog(page).getByLabel("油 (g)", {exact:true}).fill("5");
  await expect(dialog(page)).toContainText("135 g · 283.4 kcal");
  await fits(page);
  await by(page,"使用这份营养").click();
  await by(page,"添加到草稿").click();
  await expect(confirm(page)).toBeEnabled();
  await expect(ticket(page)).toContainText("283 kcal");
  await fits(page);
  await by(page,"编辑烤鸡腿（带皮）").click();
  await dialog(page).getByLabel("食物名称").fill("家常鸡腿");
  await dialog(page).getByLabel("热量 (kcal)").fill("234");
  await dialog(page).getByLabel("做法与备注").fill("这次按称过的份量");
  await dialog(page).getByLabel("餐次").selectOption("dinner");
  await fits(page);
  await by(page,"更新草稿").click();
  await expect(confirm(page)).toBeEnabled();
  await expect(ticket(page)).toContainText("234 kcal");
  await by(page,"撤销").click();
  await expect(ticket(page)).toContainText("283 kcal");
  const weight = page.getByLabel("烤鸡腿（带皮）克重");
  await weight.fill("270"); await weight.blur();
  await expect(confirm(page)).toBeEnabled();
  await expect(ticket(page)).toContainText("567 kcal");
  await page.reload();
  await expect(confirm(page)).toBeEnabled();
  await expect(weight).toHaveValue("270");
  await by(page,"重置").click();
  await expect(weight).toHaveValue("135");
  expect(await entries(page)).toHaveLength(0);
  await revealRow(page, 0);
  await page.getByLabel("烤鸡腿（带皮）要加入菜名词表吗？").selectOption("fix");
  await confirm(page).click();
  await expect(ticket(page)).toHaveCount(0);
  const saved = await entries(page);
  expect(saved).toHaveLength(1);
  expect(saved[0].nutrition.kcal).toBe(283.4);
  expect(saved[0].catalog.discard).toBe(50);
  expect(calls).toEqual([]);
});

test("查库备注 · 跨刷新改热量和单位，保留手写内容", async ({ page }) => {
  await begin(page, 34, 375);
  await by(page, "查热量 · 手动记").click();
  await by(page, "烤鸡腿").click();
  const modal = dialog(page);
  await modal.locator(".food-hit").first().click();
  await modal.getByLabel("食物总重 (g)").fill("160");
  await by(page,"使用这份营养").click();
  const note = modal.getByLabel("做法与备注");
  const memo = "蘸料单放，只吃了一半";
  await note.fill(memo);
  await by(page, "添加到草稿").click();
  await expect(confirm(page)).toBeEnabled();
  const open = by(page, "编辑烤鸡腿（带皮）");
  await page.reload();
  await open.click();
  await expect(note).toHaveValue(memo);
  const energy = modal.getByLabel("热量 (kcal)");
  await energy.fill("264");
  await expect(note).toHaveValue(memo);
  await by(page,"更新草稿").click();
  await expect(confirm(page)).toBeEnabled();
  await page.reload();
  await open.click();
  await expect(energy).toHaveValue("264");
  await expect(note).toHaveValue(memo);
  await modal.getByLabel("单位").selectOption("mL");
  await expect(note).toHaveValue(memo);
  await expect(energy).toHaveValue("");
  expect(await entries(page)).toHaveLength(0);
});

test("旧图复查 · 选择后可退出、只发文字、单次授权或撤回", async ({ page }) => {
  test.skip(!process.env.DAYBITES_TEST_POLICY?.includes("routing"));
  await begin(page, 33, 320);
  await choosePhoto(page);
  await by(page, "发送").click();
  await expect(rows(page)).toHaveCount(2);
  await page.reload();
  const link = by(page, "引用原图追问");
  await expect(link).toBeVisible();
  const requests = uploads(page);
  const sheet = page.getByRole("dialog", { name: "这次需要复查原图吗？" });
  const question = "请按画面核实数量";
  await link.click();
  await input(page).fill(question);
  await by(page, "发送").click();
  await expect(sheet).toContainText(question);
  await fits(page);
  await sheet.getByLabel("关闭", { exact: true }).click();
  await expect(input(page)).toHaveValue(question);
  expect(requests).toHaveLength(0);
  const articles = page.locator(".stream article");
  for (const [i, choice] of ["仅发送文字", "复查原图并发送", "复查原图并发送"].entries()) {
    const count = await articles.count();
    if (i) await link.click();
    await input(page).fill(i === 2 ? "仅凭文字判断，取消本次授权" : question);
    await by(page, "发送").click();
    await sheet.getByRole("button", {name: choice, exact: true}).click();
    await expect(articles).toHaveCount(count + 1);
    await expect(by(page, "取消引用原图")).toHaveCount(0);
    await expect(articles.last().getByText("查看原图复查结果")).toHaveCount(i === 1 ? 1 : 0);
    if (i === 2) await expect(articles.last()).toContainText("未复查原图");
    expect(requests.at(-1)?.includes("retryPhotoTurn")).toBe(i !== 0);
    expect(requests.at(-1)?.includes("photoReviewConfirmed")).toBe(i !== 0);
  }
  expect(await entries(page)).toHaveLength(0);
});

test("照片草稿 · 手改后追问带上最新版，刷新重置不再识图", async ({ page }) => {
  await begin(page, 20, 390);
  let turns = 0;
  page.on("request", r => {
    if (r.method() === "POST" && new URL(r.url()).pathname === "/api/v2/turns") turns++;
  });
  const file = await page.screenshot({ type:"jpeg", clip:{x:4,y:4,width:50,height:50} });
  await page.getByLabel("选择图片").setInputFiles({ name:"fixture.jpg", buffer:file, mimeType:"image/jpeg" });
  await expect(page.getByLabel("移除照片")).toBeVisible();
  await by(page, "发送").click();
  await expect(rows(page)).toHaveCount(2);
  expect(turns).toBe(1);
  await expect(confirm(page)).toBeEnabled();
  await expect(ticket(page)).toContainText("411 kcal");
  await fits(page);
  const grams = page.getByLabel("去皮烤鸡腿克重");
  await grams.fill("125");
  await input(page).fill("鸡腿旁边是番茄，不是米饭");
  await by(page, "发送").click();
  await expect(rows(page).last()).toContainText("番茄");
  await expect(grams).toHaveValue("125");
  await expect(confirm(page)).toBeEnabled();
  await page.reload();
  await expect(grams).toHaveValue("125");
  await expect(by(page,"查看第 1 张照片")).toBeVisible();
  await by(page,"重置").click();
  await expect(confirm(page)).toBeEnabled();
  await expect(grams).toHaveValue("150");
  await expect(rows(page).last()).toContainText("米饭");
  await expect(ticket(page)).toContainText("411 kcal");
  expect(turns).toBe(2);
  expect(await entries(page)).toEqual([]);
  await by(page,"放弃草稿").click();
  await expect(ticket(page)).toHaveCount(0);
});

test("照片草稿 · 一句里既改份量又加菜，没提到的手改项不动", async ({ page }) => {
  test.skip(!process.env.DAYBITES_TEST_POLICY?.endsWith(".routing"), "当前策略启用逐行修正");
  await begin(page, 32, 390);
  await choosePhoto(page);
  await by(page, "发送").click();
  await expect(confirm(page)).toBeEnabled();
  const grams = page.getByLabel("去皮烤鸡腿克重");
  await grams.fill("117");
  await input(page).fill("草稿里米饭改到65克，再补一小碗毛豆");
  await by(page, "发送").click();
  await expect(rows(page)).toHaveCount(3);
  await expect(confirm(page)).toBeEnabled();
  await page.reload();
  await expect(grams).toHaveValue("117");
  await expect(page.getByLabel("米饭克重")).toHaveValue("65");
  await expect(rows(page).last()).toContainText("毛豆");
  await by(page, "重置").click();
  await expect(rows(page)).toHaveCount(2);
  await expect(grams).toHaveValue("150");
  await expect(page.getByLabel("米饭克重")).toHaveValue("100");
  expect(await entries(page)).toEqual([]);
});

test("发图记餐 · 多选补选和移除等待发送，图文只有一次请求", async ({ page }) => {
  await begin(page, 24, 320);
  const posts = uploads(page);
  await watchPhotos(page);
  const unsent = "备注是两张图里的餐食";
  await expect(page.locator("#photo-notice")).toHaveCount(0);
  await input(page).fill(unsent);
  await choosePhoto(page, 2);
  await choosePhoto(page);
  await expect(page.getByLabel("移除照片")).toHaveCount(3);
  await page.getByLabel("移除照片").nth(1).click();
  await expect(page.locator("#photo-notice")).toContainText("发送后识别");
  await page.waitForTimeout(1450);
  await expect(input(page)).toHaveValue(unsent);
  await expect(rows(page)).toHaveCount(0);
  expect(posts).toHaveLength(0);
  await fits(page);
  await by(page, "发送").click();
  await expect(rows(page)).toHaveCount(2);
  await expect(confirm(page)).toBeEnabled();
  await expect(input(page)).toHaveValue("");
  await expect(page.getByRole("button", {name:"查看第 2 张照片"})).toBeVisible();
  await fits(page);
  expect(posts).toHaveLength(1);
  const batch = await page.evaluate(() => JSON.parse(document.body.dataset.selectedBatch!));
  expect(batch).toMatchObject({photos:2, text:unsent, ask:unsent, previous:false, draft:"[]"});
  expect(await entries(page)).toEqual([]);
});

test("发图记餐 · 再次选图保留手改草稿，用户选择合并后只入账一次", async ({ page }) => {
  await begin(page, 25, 390);
  const posts = uploads(page);
  await watchPhotos(page);
  await input(page).fill("晚餐双椒鸡捞面");
  await by(page, "发送").click();
  await expect(confirm(page)).toBeEnabled();
  const old = page.getByLabel("双椒鸡捞面克重");
  await old.fill("193");
  await old.blur();
  await choosePhoto(page);
  await by(page, "发送").click();
  await expect(page.getByLabel("去皮烤鸡腿克重")).toBeVisible();
  await expect(old).toHaveCount(0);
  expect(posts).toHaveLength(2);
  expect(await page.evaluate(() => JSON.parse(document.body.dataset.selectedBatch!)))
    .toMatchObject({previous:false, draft:"[]", history:false});
  expect(posts[1]).not.toContain("双椒鸡捞面");
  await expect(by(page, "补充上一餐")).toBeEnabled();
  await by(page, "补充上一餐").click();
  await dialog(page).getByRole("button", {name:/晚餐.*双椒鸡捞面/}).click();
  await expect(rows(page)).toHaveCount(3);
  await expect(old).toHaveValue("193");
  await expect(confirm(page)).toBeEnabled();
  await expect(page.locator(".waiting-tasks")).toHaveCount(0);
  await page.reload();
  await expect(old).toHaveValue("193");
  expect(await entries(page)).toEqual([]);
  await confirm(page).click();
  await expect(ticket(page)).toHaveCount(0);
  const saved = await entries(page);
  expect(saved).toHaveLength(3);
  expect(saved.map((f: {meal:string}) => f.meal)).toEqual(["dinner","dinner","dinner"]);
});

test("发图记餐 · 旧账不拦截新图，补记餐次不改旧账", async ({ page }) => {
  await begin(page, 26, 360);
  await input(page).fill("早餐双椒鸡捞面");
  await by(page,"发送").click();
  await expect(confirm(page)).toBeEnabled();
  await confirm(page).click();
  await expect(ticket(page)).toHaveCount(0);
  const before = await entries(page);
  await choosePhoto(page);
  await by(page, "发送").click();
  await expect(rows(page)).toHaveCount(2);
  await expect(page.getByLabel("修改预览")).toHaveCount(0);
  await expect(by(page, "作为新的一餐")).toBeVisible();
  await by(page, "补充上一餐").click();
  await dialog(page).getByRole("button", {name:/早餐.*双椒鸡捞面/}).click();
  await expect(page.getByLabel("草稿餐次")).toHaveValue("breakfast");
  await expect(confirm(page)).toBeEnabled();
  expect(await entries(page)).toEqual(before);
  await fits(page);
  await by(page,"放弃草稿").click();
  await expect(ticket(page)).toHaveCount(0);
  expect(await entries(page)).toEqual(before);
});

test("发图记餐 · 切换页面、移除和停留不上传，按回车只提交一次", async ({ page }) => {
  await begin(page, 27, 390);
  const posts = uploads(page);

  await choosePhoto(page);
  await expect(by(page, "发送")).toBeVisible();
  await page.getByRole("link", { name: "账本", exact: true }).click();
  await page.waitForTimeout(1450);
  await page.getByRole("link", { name: "主页", exact: true }).click();
  await page.getByLabel("移除照片").click();
  expect(posts).toHaveLength(0);

  await choosePhoto(page);
  const field = input(page);
  await field.focus();
  // Enter can confirm a Chinese input candidate. It must not send the photo.
  await field.dispatchEvent("keydown", { key:"Enter", isComposing:true, bubbles:true });
  await field.dispatchEvent("keydown", { key:"Enter", keyCode:229, bubbles:true });
  await field.press("Shift+Enter");
  await expect(field).toHaveValue("\n");
  await page.waitForTimeout(1450);
  expect(posts).toHaveLength(0);
  await field.press("Enter");
  await expect(rows(page)).toHaveCount(2);
  expect(posts).toHaveLength(1);
});

test("发图记餐 · 识别失败只保留本机预览和输入，用户可重试", async ({ page }) => {
  await begin(page, 28, 390);
  const posts = uploads(page);
  await page.route("**/api/v2/turns", route => route.fulfill({
    status: 429, json: {error:"识别服务稍后可用"},
  }), {times: 1});
  await input(page).fill("保留这段未发送的文字");
  await choosePhoto(page);
  await by(page, "发送").click();
  await expect(page.locator(".stream").getByRole("alert")).toContainText("识别服务稍后可用");
  await page.waitForTimeout(1400);
  await expect(page.getByLabel("移除照片")).toBeVisible();
  await expect(input(page)).toHaveValue("保留这段未发送的文字");
  expect(posts).toHaveLength(1);
  await by(page, "发送").click();
  await expect(rows(page)).toHaveCount(2);
  expect(posts).toHaveLength(2);
  expect(await entries(page)).toEqual([]);
});

test("发图记餐 · 识别中的补充只发文字，接到当前草稿", async ({ page }) => {
  await begin(page, 29, 360);
  const posts = uploads(page);
  let release!: () => void;
  const waiting = new Promise<void>(r => { release = r; });
  await page.route("**/api/v2/turns", async route => {
    await waiting;
    await route.continue();
  }, {times: 1});
  await choosePhoto(page);
  await by(page, "发送").click();
  try {
    await expect(by(page, "停止")).toBeVisible();
    await input(page).fill("补一小碗毛豆");
    await by(page,"发送").click();
    await expect(page.getByText(/已收到 1 条补充/)).toBeVisible();
  } finally { release(); }
  await expect(rows(page)).toHaveCount(3);
  await expect(rows(page).last()).toContainText("毛豆");
  expect(posts).toHaveLength(2);
  expect(await entries(page)).toEqual([]);
});

test("发图记餐 · 停止后不重传，原草稿和没发出的文字都能保留", async ({ page }) => {
  await begin(page, 30, 390);
  await input(page).fill("晚餐双椒鸡捞面");
  await by(page, "发送").click();
  await expect(confirm(page)).toBeEnabled();
  const old = page.getByLabel("双椒鸡捞面克重");
  await old.fill("191");
  await input(page).fill("稍后再说");
  const posts = uploads(page);
  let release!: () => void;
  const stopping = new Promise<void>(r => { release = r; });
  await page.route("**/api/v2/turns", async route => {
    await stopping;
    await route.abort();
  }, {times: 1});
  await choosePhoto(page);
  await by(page, "发送").click();
  try {
    await expect.poll(() => posts.length).toBe(1);
    await by(page, "停止").click();
  } finally { release(); }
  await expect(page.locator(".stream").getByRole("alert")).toContainText("已停止");
  await expect(by(page, "发送")).toBeVisible();
  await page.waitForTimeout(1400);
  expect(posts).toHaveLength(1);
  await expect(input(page)).toHaveValue("稍后再说");
  await page.getByLabel("移除照片").click();
  await expect(old).toHaveValue("191");
  await expect(confirm(page)).toBeEnabled();
  expect(await entries(page)).toEqual([]);
});

test("发图记餐 · 粘贴和拖入同一张图只提示重复，不擅自合并", async ({ page }) => {
  await begin(page, 31, 320);
  const file = await page.screenshot({type:"jpeg", clip:{x:4,y:4,width:50,height:50}});
  const drop = async (paste:boolean) => input(page).evaluate((el, {bytes, paste}) => {
    const files = new DataTransfer();
    files.items.add(new File([new Uint8Array(bytes)],"fixture.jpg",{type:"image/jpeg"}));
    const event = new Event(paste ? "paste" : "drop", {bubbles:true, cancelable:true});
    Object.defineProperty(event, paste ? "clipboardData" : "dataTransfer",{value:files});
    el.dispatchEvent(event);
  }, {bytes:[...file],paste});
  const posts = uploads(page);
  await drop(true);
  await expect(page.getByLabel("移除照片")).toBeVisible();
  await page.waitForTimeout(1400);
  expect(posts).toHaveLength(0);
  await by(page, "发送").click();
  await expect(rows(page)).toHaveCount(2);
  await expect(confirm(page)).toBeEnabled();
  await drop(false);
  await expect(page.getByLabel("移除照片")).toBeVisible();
  await page.waitForTimeout(1400);
  expect(posts).toHaveLength(1);
  await by(page, "发送").click();
  await expect(page.locator(".photo-placement")).toContainText("可能重复");
  await expect(rows(page)).toHaveCount(2);
  await by(page, "作为新的一餐").click();
  await expect(page.locator(".waiting-tasks")).toBeVisible();
  await expect(confirm(page)).toBeEnabled();
  await fits(page);
  expect(posts).toHaveLength(2);
  expect(await entries(page)).toEqual([]);
});

test("手动草稿 · 自填营养、复制、移除、撤销、改餐次和改日期", async ({ page }) => {
  await begin(page,21,1280);
  await by(page,"查热量 · 手动记").click();
  await by(page,"手动填写").click();
  await dialog(page).getByLabel("食物名称").fill("汤面");
  await dialog(page).getByLabel("热量 (kcal)").fill("320");
  await dialog(page).getByLabel("蛋白质 (g)").fill("18");
  await dialog(page).getByLabel("份量").pressSequentially("200");
  await expect(dialog(page).getByLabel("热量 (kcal)")).toHaveValue("320");
  await dialog(page).getByLabel("做法与备注").fill("汤喝一半");
  await by(page,"添加到草稿").click();
  await expect(confirm(page)).toBeEnabled();
  await ticket(page).locator(".basis summary").click();
  await by(page,"复制一份").click();
  await expect(rows(page)).toHaveCount(2);
  await expect(ticket(page)).toContainText("640 kcal");
  await revealRow(page, 1);
  await by(page,"移除汤面").last().click();
  await by(page,"添加").click();
  await by(page,"米饭").click();
  await dialog(page).locator(".food-hit").first().click();
  await by(page,"使用这份营养").click();
  await by(page,"添加到草稿").click();
  await expect(ticket(page)).toContainText("470 kcal");
  await page.getByLabel("草稿餐次").selectOption("lunch");
  await by(page,"日期").click();
  await page.getByLabel("用餐日期").fill("2026-09-02");
  await expect(ticket(page)).toContainText("2026-09-02");
  await by(page,"撤销").click();
  await expect(ticket(page)).toContainText("今天");
  await by(page,"收起").click();
  await fits(page);
  await revealRow(page, 1);
  await by(page,"移除熟米饭").click();
  await expect(confirm(page)).toBeEnabled();
  await revealRow(page, 0);
  await by(page,"移除汤面").click();
  await expect(ticket(page)).toHaveCount(0);
  await by(page,"撤销移除").click();
  await confirm(page).click();
  await expect(ticket(page)).toHaveCount(0);
  const saved = await entries(page);
  expect(saved).toHaveLength(1);
  expect(saved[0].nutrition.protein).toBe(18);
  expect(saved[0].nutrition.fat).toBeNull();
  expect(saved[0].note).toBe("汤喝一半");
});

test("烤鸡腿信息不足时可直接选做法且不动原账", async ({page})=>{
  await begin(page, 22, 375);
  await input(page).fill("午餐带骨烤鸡腿150克");
  await by(page,"发送").click();
  await expect(ticket(page)).toContainText("热量未知");
  await revealRow(page, 0);
  await by(page,"核对做法 带骨烤鸡腿").click();
  await dialog(page).locator(".food-hit").filter({hasText:"去皮"}).first().click();
  await expect(by(page,"使用这份营养")).toBeDisabled();
  await dialog(page).getByLabel("骨头或剩余 (g)").fill("50");
  await expect(dialog(page)).toContainText("100 g · 174 kcal");
  await by(page,"使用这份营养").click();
  await by(page,"更新草稿").click();
  await expect(confirm(page)).toBeEnabled();
  await expect(ticket(page)).toContainText("174 kcal");
  await by(page,"重置").click();
  await expect(ticket(page)).toContainText("热量未知");
  await expect(page.getByLabel("带骨烤鸡腿克重")).toHaveValue("150");
  expect(await entries(page)).toHaveLength(0);
});

test("草稿冲突 · 前台恢复保留本页手改，另存后只确认最新份量", async ({page}) => {
  await begin(page, 23, 390);
  await by(page,"查热量 · 手动记").click();
  await by(page,"米饭").click();
  await dialog(page).locator(".food-hit").first().click();
  await by(page,"使用这份营养").click();
  await by(page,"添加到草稿").click();
  await expect(confirm(page)).toBeEnabled();
  await by(page,"编辑熟米饭").click();
  await dialog(page).getByLabel("份量").fill("222");
  const other = await page.context().newPage();
  await other.clock.setFixedTime(at(12));
  await other.goto("/");
  await expect(confirm(other)).toBeEnabled();
  const elsewhere = other.getByLabel("熟米饭克重");
  await elsewhere.fill("130"); await elsewhere.blur();
  await expect(ticket(other)).toContainText("195 kcal");
  await expect(confirm(other)).toBeEnabled();
  await page.bringToFront();
  const refresh = page.waitForResponse(r => r.url().includes("/api/v2/tasks?day="));
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await refresh;
  await expect(dialog(page).getByLabel("份量")).toHaveValue("222");
  await by(page,"更新草稿").click();
  await expect(by(page, "取回服务器版本")).toBeVisible();
  await expect(confirm(page)).toBeDisabled();
  await by(page, "另存为新草稿").click();
  await expect(confirm(page)).toBeEnabled();
  const grams = page.getByLabel("熟米饭克重");
  await expect(grams).toHaveValue("222");
  expect(await entries(page)).toHaveLength(0);

  // Hold the first POST response while a second complete edit reaches the UI.
  let release!: () => void;
  const hold = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/api/v2/proposals", async route => {
    const response = await route.fetch();
    await hold;
    await route.fulfill({response});
  }, {times:1});
  const pending = page.waitForRequest("**/api/v2/proposals");
  await grams.fill("140"); await grams.blur();
  await pending;
  await grams.fill("160"); await grams.blur();
  await expect(confirm(page)).toBeDisabled();
  release();
  await expect(confirm(page)).toBeEnabled();
  await expect(ticket(page)).toContainText("240 kcal");

  // A temporary outage leaves the complete local draft usable and retryable.
  await page.route("**/api/v2/proposals", route => route.fulfill({
    status: 503, json: {error: "暂时无法同步"},
  }), {times:1});
  await grams.fill("162"); await grams.blur();
  await expect(by(page, "重试同步")).toBeVisible();
  await expect(confirm(page)).toBeDisabled();
  await expect(grams).toHaveValue("162");
  await by(page, "重试同步").click();
  await expect(confirm(page)).toBeEnabled();
  await expect(ticket(page)).toContainText("243 kcal");
  await confirm(page).click();
  await expect(ticket(page)).toHaveCount(0);
  const saved = await entries(page);
  expect(saved).toHaveLength(1);
  expect(saved[0].amount).toBe(162);
  await other.close();
});

async function seedLunch(page: Page, amounts: number[]) {
  const data = {
    kind: "save", requestId: crypto.randomUUID(), day: localDay(testDate), meal: "lunch", status: "recorded",
    changes: amounts.map(amount => ({ entryId: null, food: {
      name:"甜玉米", amount, unit:"g", category:"food", weight:"cooked", note:"",
      source:"manual", explicitAmount:true, nutrition:{kcal:110, carbs:25, fat:0, protein:2},
    }})),
  };
  const created = await page.request.post("/api/ledger", {headers:{origin:new URL(page.url()).origin}, data});
  expect(created.ok()).toBeTruthy();
  await page.reload();
  await expect(input(page)).toBeEnabled();
}

async function writeTurn(page: Page, message: string) {
  const stream = page.locator(".stream article");
  const count = await stream.count();
  await input(page).fill(message);
  await by(page,"发送").click();
  await expect(stream).toHaveCount(count + 1);
}

test("多轮 · 撤回取消选项，刷新不能用旧动作生成预览", async ({ page }) => {
  test.skip(!process.env.DAYBITES_TEST_POLICY?.includes("routing"));
  await begin(page, 35, 390);
  await seedLunch(page, [110,160]);
  const original = await entries(page);
  const choices = page.getByRole("group",{name:"选择修改对象"});
  await writeTurn(page, "把午餐甜玉米改成81克");
  await expect(choices).toBeVisible();
  await writeTurn(page, "第二份，别改了");
  await expect(choices).toHaveCount(0);
  await page.reload();
  await expect(input(page)).toBeEnabled();
  await expect(choices).toHaveCount(0);
  await writeTurn(page, "第二份");
  await expect(page.getByLabel("修改预览")).toHaveCount(0);
  expect(await entries(page)).toEqual(original);
});

test("多轮 · 同时改量并汇总，刷新后确认同一预览",async ({page})=>{
  test.skip(!process.env.DAYBITES_TEST_POLICY?.includes("routing"));
  await begin(page,36,375);
  await seedLunch(page, [100]);
  const stages: string[] = [];
  await page.exposeFunction("observeStage", (stage: string) => { stages.push(stage); });
  await page.evaluate(() => window.addEventListener("daybites:route", event => {
    void (window as unknown as {observeStage(s: string): Promise<void>})
      .observeStage((event as CustomEvent<string>).detail);
  }));
  const accepted = page.waitForResponse(r =>
    r.request().method() === "POST" && r.url().endsWith("/api/v2/turns"),
  );
  await writeTurn(page, "把午餐甜玉米改成300克，再告诉我全天吃了多少");
  const request = await accepted;
  const task = await request.json();
  const path = "/api/v2/tasks/" + encodeURIComponent(task.taskId);
  const scope = request.request().headers()["x-daybites-scope"];
  const readTask = async () => {
    const response = await page.request.get(path, {
      headers: { ...versionHeader, "X-DayBites-Scope": scope },
    });
    expect(response.ok()).toBe(true);
    return response.json();
  };
  const preview=page.getByLabel("修改预览");
  await expect(preview).toContainText("300 g");
  await expect(page.locator(".stream")).toContainText("热量合计 330 kcal");
  await expect.poll(() => stages).toContain("presented");
  expect(stages).toEqual(expect.arrayContaining(["input", "fresh"]));
  const before = await readTask();
  expect(before.turnId).toBe(task.turnId);
  expect(before.result.proposal).toBeDefined();
  await page.reload();
  await expect(preview).toBeVisible();
  await expect(page.locator(".stream")).toContainText("热量合计 330 kcal");
  expect((await entries(page))[0].amount).toBe(100);
  const restored = await readTask();
  expect(restored.result.proposal).toEqual(before.result.proposal);
  const commit = page.waitForResponse(r => r.url().endsWith(path + "/confirm"));
  await by(page, "确认修改").click();
  const receipt = await (await commit).json();
  expect(receipt.result.kind).toBe("receipt");
  await expect(preview).toHaveCount(0);
  await page.reload();
  await expect(input(page)).toBeEnabled();
  expect((await entries(page)).map((row: {amount:number}) => row.amount)).toEqual([300]);
});

test("日期 · 无问号的未来饮食咨询可达，未来记餐被拦截", async ({page})=>{
  test.skip(!process.env.DAYBITES_TEST_POLICY?.includes("routing"));
  await begin(page,37,360);
  const requests=uploads(page);
  for(const suffix of ["","？"]) {
    await writeTurn(page,"明天午饭可能会点汉堡，能给点思路吗"+suffix);
    await expect(ticket(page)).toHaveCount(0);
  }
  await input(page).fill("明天午餐牛奶200毫升");
  await by(page,"发送").click();
  await expect(page.getByText(/只能记今天或更早/)).toBeVisible();
  expect(requests).toHaveLength(2);
  expect(await entries(page)).toHaveLength(0);
});


test("照片追问的确认和取消不等于确认记账或丢弃草稿", async ({page}) => {
  test.skip(!process.env.DAYBITES_TEST_POLICY?.includes("routing"));
  await begin(page, 38, 390);
  await choosePhoto(page);
  await by(page, "发送").click();
  await expect(rows(page)).toHaveCount(2);
  await expect(confirm(page)).toBeEnabled();
  await by(page, "引用原图追问").click();
  const writes: string[] = [];
  page.on("request", r => {
    if (r.method() === "POST" && /\/(?:confirm|cancel|turns)$/.test(r.url())) writes.push(r.method());
  });
  for (const command of ["确认", "取消"]) {
    await input(page).fill(command);
    await by(page, "发送").click();
    await expect(page.getByText(/请先取消引用原图/)).toBeVisible();
    // While typing, the mobile ticket collapses to a summary.
    await expect(page.getByRole("complementary", { name: "待确认草稿" })).toContainText("2 项");
    await expect(input(page)).toHaveValue(command);
  }
  await by(page, "取消引用原图").click();
  await input(page).fill("不改了");
  await by(page, "发送").click();
  await expect(page.getByText(/已保留草稿/)).toBeVisible();
  await page.reload();
  await expect(rows(page)).toHaveCount(2);
  expect(await entries(page)).toEqual([]);
  expect(writes).toEqual([]);
});

test("多轮 · 刷新后选择目标餐次，只移动已选中的那一份", async ({ page }) => {
  test.skip(!process.env.DAYBITES_TEST_POLICY?.includes("routing"));
  await begin(page, 39, 320);
  await seedLunch(page, [113, 172]);
  const original = await entries(page);
  await writeTurn(page, "想给午餐的甜玉米换个餐次");
  const choices = page.getByRole("group", { name: "选择修改对象" });
  await choices.getByRole("button", { name: /172/ }).click();
  const meals = page.getByRole("group", { name: "选择目标餐次" });
  await expect(meals.getByRole("button")).toHaveCount(3);
  await expect(meals.getByRole("button", { name: "午餐" })).toHaveCount(0);
  await page.reload();
  await expect(meals).toBeVisible();
  await meals.getByRole("button", { name: "晚餐" }).click();
  const preview = page.getByLabel("修改预览");
  await expect(preview).toContainText("晚餐");
  await expect(preview).toContainText("172");
  await expect(preview).not.toContainText("113 g");
  await expect(meals).toHaveCount(0);
  expect(await entries(page)).toEqual(original);
});

test("容量 · 手改毫升后刷新、确认和入账均保留原单位", async ({ page }) => {
  await begin(page, 40, 320);
  await writeTurn(page, "今天午餐喝了牛奶250毫升");
  const volume = ticket(page).getByLabel(/牛奶毫升数$/);
  await expect(volume).toHaveValue("250");
  await volume.fill("180");
  await volume.blur();
  await expect(confirm(page)).toBeEnabled();
  await fits(page);
  await expect.poll(async () => (await entries(page)).length).toBe(0);
  await page.reload();
  await expect(volume).toHaveValue("180");
  await expect(rows(page).first()).toContainText("mL");
  await confirm(page).click();
  await expect(ticket(page)).toHaveCount(0);
  const saved = await entries(page);
  expect(saved).toHaveLength(1);
  expect(saved[0]).toMatchObject({ amount:180, unit:"mL" });
  if (!process.env.DAYBITES_TEST_POLICY?.includes("routing")) return;
  await writeTurn(page, "午餐的牛奶只喝了120毫升");
  const preview = page.getByLabel("修改预览");
  await expect(preview).toContainText("120 mL");
  await page.reload();
  await expect(preview).toContainText("120 mL");
  expect((await entries(page))[0]).toMatchObject({ amount:180, unit:"mL" });
  await by(page, "确认修改").click();
  await expect(preview).toHaveCount(0);
  expect((await entries(page))[0]).toMatchObject({ amount:120, unit:"mL" });
});

test("凌晨选图 · 日期待选时手改和刷新仍保留，选定昨天才可入账", async ({ page }) => {
  await begin(page, 41, 360, at(1));
  const posts = uploads(page);
  await choosePhoto(page);
  await by(page, "发送").click();
  await expect(rows(page)).toHaveCount(2);
  const dates = ticket(page).locator(".date-question");
  await expect(dates).toBeVisible();
  await expect(confirm(page)).toBeDisabled();
  const grams = page.getByLabel("去皮烤鸡腿克重");
  const saved = page.waitForResponse("**/api/v2/proposals");
  await grams.fill("163"); await grams.blur();
  expect((await saved).ok()).toBeTruthy();
  await page.reload();
  await expect(grams).toHaveValue("163");
  await expect(dates).toBeVisible();
  await expect(confirm(page)).toBeDisabled();
  const previous = localDay(at(1, -1));
  expect(await entries(page, previous)).toEqual([]);
  await dates.getByRole("button", { name: /昨天/ }).click();
  await expect(confirm(page)).toBeEnabled();
  await confirm(page).click();
  await expect(ticket(page)).toHaveCount(0);
  expect(await entries(page)).toEqual([]);
  const yesterday = await entries(page, previous);
  expect(yesterday).toHaveLength(2);
  expect(yesterday).toContainEqual(expect.objectContaining({ name:"去皮烤鸡腿", amount:163 }));
  expect(posts).toHaveLength(1);
});

async function crossMidnight(page: Page) {
  await page.clock.setFixedTime(at(0));
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
}

test("跨日识图 · 不重传，旧草稿可找回并合并，确认只记到原日期", async ({ page }) => {
  await begin(page, 42, 390, at(23, -1));
  const posts = uploads(page);
  const yesterday = localDay(at(23, -1));
  await input(page).fill("晚餐双椒鸡捞面");
  await by(page, "发送").click();
  await expect(confirm(page)).toBeEnabled();
  const old = page.getByLabel("双椒鸡捞面克重");
  await old.fill("193"); await old.blur();
  await expect(confirm(page)).toBeEnabled();

  // Hold only delivery of the real response. Reconstructing a multipart
  // request with route.fetch can drop the photo bytes in WebKit.
  await page.evaluate(() => {
    const send = window.fetch;
    const hold = new Promise<void>(resolve =>
      window.addEventListener("deliver-turn", () => resolve(), { once:true }));
    window.fetch = async (url, init) => {
      const result = await send(url, init);
      if (init?.body instanceof FormData && init.body.has("photo")) await hold;
      return result;
    };
  });
  const sending = page.waitForResponse("**/api/v2/turns");

  await choosePhoto(page);
  await by(page, "发送").click();
  expect((await sending).ok()).toBeTruthy();
  await input(page).fill("没发出的说明");
  await crossMidnight(page);
  await page.evaluate(() => window.dispatchEvent(new Event("deliver-turn")));
  await expect(rows(page)).toHaveCount(2);
  await expect(ticket(page)).toContainText(yesterday);
  await expect(by(page, "反馈今日对话")).toHaveCount(0);
  await expect(input(page)).toHaveCount(0);
  await expect(confirm(page)).toBeEnabled();
  const grams = page.getByLabel("去皮烤鸡腿克重");
  await page.route("**/api/v2/proposals", route => route.fulfill({
    status:503, json:{ error:"暂时无法同步" },
  }), { times:1 });
  await grams.fill("168"); await grams.blur();
  await expect(by(page, "重试同步")).toBeVisible();
  await expect(by(page, "进入今天")).toBeDisabled();
  await expect(grams).toHaveValue("168");
  await expect(confirm(page)).toBeDisabled();
  await by(page, "重试同步").click();
  await expect(confirm(page)).toBeEnabled();
  await fits(page);
  await by(page, "进入今天").click();
  await expect(input(page)).toHaveValue("没发出的说明");
  await expect(ticket(page)).toHaveCount(0);
  await expect(by(page, "查看昨日待办")).toBeVisible();
  await page.reload();
  await by(page, "查看昨日待办").click();
  await expect(grams).toHaveValue("168");
  await by(page, "补充上一餐").click();
  await dialog(page).getByRole("button", {name:/晚餐.*双椒鸡捞面/}).click();
  await expect(rows(page)).toHaveCount(3);
  await expect(old).toHaveValue("193");
  await expect(grams).toHaveValue("168");
  await expect(confirm(page)).toBeEnabled();
  expect(await entries(page, yesterday)).toEqual([]);
  await confirm(page).click();
  await expect(input(page)).toBeEnabled();
  await expect(ticket(page)).toHaveCount(0);
  await expect(by(page, "查看昨日待办")).toHaveCount(0);
  await expect(page.getByText("已更新 " + yesterday + " 的账本")).toBeVisible();
  expect(await entries(page)).toEqual([]);
  const items = await entries(page, yesterday);
  expect(items).toHaveLength(3);
  expect(items.map((row: {amount:number}) => row.amount)).toEqual(expect.arrayContaining([193,168]));
  expect(posts).toHaveLength(2);
});

test("跨日待发送 · 图文在本机保留，点击发送后日期仍需选择", async ({ page }) => {
  await begin(page, 43, 320, at(23, -1));
  const posts = uploads(page);
  await input(page).fill("新的一天再补充");
  await choosePhoto(page);
  await crossMidnight(page);
  await expect(page.locator("#photo-notice")).toContainText("发送后识别");
  await page.waitForTimeout(1400);
  expect(posts).toHaveLength(0);
  await expect(input(page)).toHaveValue("新的一天再补充");
  await by(page, "发送").click();
  await expect(rows(page)).toHaveCount(2);
  await expect(confirm(page)).toBeDisabled();
  await ticket(page).locator(".date-question").getByRole("button", { name:/今天/ }).click();
  await expect(confirm(page)).toBeEnabled();
  expect(posts).toHaveLength(1);
  await expect(input(page)).toHaveValue("");
  expect(await entries(page)).toEqual([]);
});

test("草稿操作 · 顶部收起、键盘切换、连续加减与精确输入", async ({ page }) => {
  // Exercise the iOS touch path even in desktop WebKit. Hiding or moving the
  // field on pointerdown can make the release land outside the editor.
  await page.addInitScript(() => {
    const supports = CSS.supports.bind(CSS);
    CSS.supports = (property: string, value?: string) => property === "-webkit-touch-callout"
      ? true : value === undefined ? supports(property) : supports(property, value);
    document.addEventListener("pointerdown", e => {
      if (e.pointerType === "touch" && e.target instanceof HTMLTextAreaElement &&
          e.target.closest(".composer") && getComputedStyle(e.target).opacity === "0")
        e.target.dataset.hiddenDuringTap = "true";
    });
  });
  await begin(page, 44, 320);
  const nav = page.getByRole("navigation", { name: "主导航" });
  const box = input(page), stream = page.locator(".stream");
  await expect(nav.getByRole("link")).toHaveCount(4);
  const layout = () => nav.evaluate(el => ({
    background: getComputedStyle(el).backgroundColor,
    positions: [...el.querySelectorAll("a")].map(a => a.getBoundingClientRect().x),
  }));
  const initial = await layout();
  for (const name of ["我的", "食品库", "账本", "主页"]) {
    const link = nav.getByRole("link", { name, exact: true });
    await link.tap();
    await expect(link).toHaveAttribute("aria-current", "page");
    await expect(nav.locator("[aria-current]")).toHaveCount(1);
    expect.soft(await layout()).toEqual(initial);
  }
  await expect(by(page,"发送")).toBeHidden();
  await box.tap();
  await expect(nav).toBeHidden();
  await expect(page.locator(".composer")).toHaveClass(/expanded/);
  // Simulate a home indicator and a standalone keyboard that resizes both viewports.
  await page.locator(".lab-shell").evaluate(el => (el as HTMLElement).style.setProperty("--bar-gap", "34px"));
  await expect(page.locator(".bite")).toHaveCSS("padding-bottom", "34px");
  await page.setViewportSize({width: 320, height: 410});
  await expect(page.locator(".bite")).toHaveCSS("padding-bottom", "6px");
  const bounds = await page.locator(".composer").boundingBox();
  expect(bounds!.height).toBeLessThanOrEqual(81);
  expect(410 - bounds!.y - bounds!.height).toBeCloseTo(6, 0);
  await page.setViewportSize({width: 320, height: 760});
  await expect(page.locator(".bite")).toHaveCSS("padding-bottom", "34px");
  await box.blur();
  await expect(nav).toHaveCSS("bottom", "34px");
  await page.locator(".lab-shell").evaluate(el => (el as HTMLElement).style.removeProperty("--bar-gap"));
  await box.tap();
  await box.fill("午餐双椒鸡捞面");
  await by(page,"发送").tap();
  await expect(confirm(page)).toBeEnabled();
  await expect(nav).toBeVisible();
  const list = await ticket(page).locator(".draft-items").elementHandle();
  const grams = page.getByLabel("双椒鸡捞面克重");
  const plus = by(page, "双椒鸡捞面增加10克");
  const minus = by(page, "双椒鸡捞面减少10克");
  await expect(grams).toHaveValue("400");
  for (const width of [320, 375, 440]) {
    await page.setViewportSize({width, height: 760});
    await fits(page);
    expect(await ticket(page).evaluate(el => el.getBoundingClientRect().bottom))
      .toBeLessThanOrEqual((await stream.boundingBox())!.y + 1);
    expect(await rows(page).first().evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBeTruthy();
  }
  await by(page,"营养").tap();
  await expect(ticket(page).locator(".draft-nutrients")).toBeVisible();
  const top = (await ticket(page).boundingBox())!.y;
  await by(page, "收起草稿").tap();
  expect((await ticket(page).boundingBox())!.y).toBe(top);
  await expect(plus).toBeHidden();
  await expect(confirm(page)).toBeHidden();
  expect((await ticket(page).boundingBox())!.height).toBeLessThan(57);
  for (const word of ["再", "次", "输入"]) {
    const previous = await box.inputValue();
    await box.tap();
    await expect(box).toBeFocused();
    await expect(box).not.toHaveAttribute("data-hidden-during-tap", "true");
    await page.keyboard.press("End");
    await page.keyboard.insertText(word);
    await expect(box).toHaveValue(previous + word);
    await stream.tap({ position: {x: 4, y: 5} });
    await expect(nav).toBeVisible();
  }
  await box.tap();
  await expect(box).toBeFocused();
  await box.fill("还在输入");
  await expect(nav).toBeHidden();
  await box.blur();
  await expect(nav).toBeVisible();
  await expect(by(page, "展开草稿")).toBeVisible();
  await by(page, "展开草稿").tap();
  await expect(ticket(page).locator(".draft-nutrients")).toBeVisible();
  await by(page,"营养").tap();
  await box.tap();
  await expect(grams).toBeHidden();
  await by(page, "展开草稿").tap();
  await expect(grams).toBeVisible();
  await expect(box).toHaveValue("还在输入");
  expect(await list!.evaluate(el => el === document.querySelector(".draft-items"))).toBeTruthy();
  await box.fill("");
  await box.blur();
  await plus.tap(); await plus.tap(); await plus.tap(); await minus.tap();
  await expect(grams).toHaveValue("420");
  await expect(ticket(page)).toContainText(Math.round(690 * 420 / 400) + " kcal");
  await by(page,"撤销").tap();
  await expect(grams).toHaveValue("430");
  await grams.fill("117.5");
  await plus.tap();
  await expect(grams).toHaveValue("127.5");
  await grams.blur();
  await expect(confirm(page)).toBeEnabled();
  await page.reload();
  await expect(grams).toHaveValue("127.5");
  await grams.fill("10"); await grams.blur();
  await expect(minus).toBeDisabled();
  await expect(plus).toBeEnabled();
  await by(page, "重置").tap();
  await expect(grams).toHaveValue("400");
  expect(await entries(page)).toEqual([]);
});

test("聊天输入 · 文字同时换菜和排除部位，不动手改行，原稿能恢复", async ({ page }) => {
  test.skip(!process.env.DAYBITES_TEST_POLICY?.endsWith(".routing"));
  await begin(page, 45, 375);
  const box = input(page);
  const send = async (text: string) => {
    await box.fill(text);
    await by(page,"发送").click();
    await expect(confirm(page)).toBeEnabled();
  };
  await send("午餐有牛排、水煮蛋和豆乳");
  const liquid = page.getByLabel("豆乳毫升数");
  await by(page, "豆乳减少10毫升").click();
  await expect(liquid).toHaveValue("190");
  await send("这份是鲈鱼不是牛排，鸡蛋没吃蛋黄");
  await expect(page.getByLabel("鲈鱼克重")).toHaveValue("120");
  await expect(page.getByLabel("水煮蛋（去蛋黄）克重")).toHaveValue("65");
  await expect(liquid).toHaveValue("190");
  await page.reload();
  await expect(liquid).toHaveValue("190");
  await by(page,"重置").click();
  await expect(page.getByLabel("牛排克重")).toHaveValue("120");
  await expect(page.getByLabel("水煮蛋克重")).toHaveValue("100");
  await expect(liquid).toHaveValue("200");
  expect(await entries(page)).toEqual([]);
});
