import { expect, test, type Page } from "@playwright/test";
import { localDay } from "../src/lib/meal-date";

const by = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
const input = (page: Page) => page.getByLabel("记餐输入框");
const ticket = (page: Page) => page.locator(".dock .ticket");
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

async function begin(page: Page, id: number, width: number) {
  await page.setViewportSize({ width, height: width > 700 ? 900 : 760 });
  await page.goto("/");
  await page.getByLabel("邀请码").fill("daybites-local-test-only-" + id);
  await by(page, "进入食迹").click();
  await expect(input(page)).toBeEnabled();
}

async function entries(page: Page) {
  return (await (await page.request.get("/api/ledger?day=" + localDay())).json()).entries;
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
  await page.getByLabel("烤鸡腿（带皮）要加入菜名词表吗？").selectOption("fix");
  await confirm(page).click();
  await expect(ticket(page)).toHaveCount(0);
  const saved = await entries(page);
  expect(saved).toHaveLength(1);
  expect(saved[0].nutrition.kcal).toBe(283.4);
  expect(saved[0].catalog.discard).toBe(50);
  expect(calls).toEqual([]);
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

test("选图预填 · 多选补选、移除与未发送文字互不干扰", async ({ page }) => {
  await begin(page, 24, 320);
  const posts = uploads(page);
  await watchPhotos(page);
  const unsent = "留在输入框里的备注";
  await expect(page.locator("#photo-notice")).toContainText("自动上传");
  await input(page).fill(unsent);
  await choosePhoto(page, 2);
  await choosePhoto(page);
  await expect(page.getByLabel("移除照片")).toHaveCount(3);
  await page.getByLabel("移除照片").nth(1).click();
  await expect(rows(page)).toHaveCount(2);
  await expect(confirm(page)).toBeEnabled();
  await expect(input(page)).toHaveValue(unsent);
  await expect(page.getByRole("button", {name:"查看第 2 张照片"})).toBeVisible();
  await fits(page);
  expect(posts).toHaveLength(1);
  const batch = await page.evaluate(() => JSON.parse(document.body.dataset.selectedBatch!));
  expect(batch).toMatchObject({photos:2, text:"", ask:"", newMeal:"1", previous:false, draft:"[]", history:false});
  expect(posts[0]).not.toContain(unsent);
  expect(await entries(page)).toEqual([]);
});

test("选图预填 · 再次选图保留手改草稿，用户选择合并后只入账一次", async ({ page }) => {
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

test("选图预填 · 旧账不拦截新图，补记餐次不改旧账", async ({ page }) => {
  await begin(page, 26, 360);
  await input(page).fill("早餐双椒鸡捞面");
  await by(page,"发送").click();
  await expect(confirm(page)).toBeEnabled();
  await confirm(page).click();
  await expect(ticket(page)).toHaveCount(0);
  const before = await entries(page);
  await choosePhoto(page);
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

test("选图预填 · 本地裁剪模式、移除、手动恢复均不重复上传", async ({ page }) => {
  await begin(page, 27, 390);
  const posts = uploads(page);
  await by(page, "先裁剪").click();
  await choosePhoto(page);
  await expect(by(page, "识别照片")).toBeVisible();
  // Cross the auto-upload window in local-only mode, then remove it.
  await page.waitForTimeout(1450);
  await page.getByLabel("移除照片").click();
  expect(posts).toHaveLength(0);
  await by(page, "恢复自动识别").click();
  await choosePhoto(page);
  await by(page,"暂停上传").click();
  await page.waitForTimeout(1450);
  expect(posts).toHaveLength(0);
  await by(page, "识别照片").click();
  await expect(rows(page)).toHaveCount(2);
  expect(posts).toHaveLength(1);
});

test("选图预填 · 识别失败只保留本机预览和输入，用户可重试", async ({ page }) => {
  await begin(page, 28, 390);
  const posts = uploads(page);
  await page.route("**/api/v2/turns", route => route.fulfill({
    status: 429, json: {error:"识别服务稍后可用"},
  }), {times: 1});
  await input(page).fill("保留这段未发送的文字");
  await choosePhoto(page);
  await expect(page.locator(".stream").getByRole("alert")).toContainText("识别服务稍后可用");
  await page.waitForTimeout(1400);
  await expect(page.getByLabel("移除照片")).toBeVisible();
  await expect(input(page)).toHaveValue("保留这段未发送的文字");
  expect(posts).toHaveLength(1);
  await by(page, "识别照片").click();
  await expect(rows(page)).toHaveCount(2);
  expect(posts).toHaveLength(2);
  expect(await entries(page)).toEqual([]);
});

test("选图预填 · 识别中的补充只发文字，接到当前草稿", async ({ page }) => {
  await begin(page, 29, 360);
  const posts = uploads(page);
  let release!: () => void;
  const waiting = new Promise<void>(r => { release = r; });
  await page.route("**/api/v2/turns", async route => {
    await waiting;
    await route.continue();
  }, {times: 1});
  await choosePhoto(page);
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

test("选图预填 · 停止后不重传，原草稿和没发出的文字都能保留", async ({ page }) => {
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
  try {
    await expect.poll(() => posts.length).toBe(1);
    await by(page, "停止").click();
  } finally { release(); }
  await expect(page.locator(".stream").getByRole("alert")).toContainText("已停止");
  await expect(by(page, "识别照片")).toBeVisible();
  await page.waitForTimeout(1400);
  expect(posts).toHaveLength(1);
  await expect(input(page)).toHaveValue("稍后再说");
  await page.getByLabel("移除照片").click();
  await expect(old).toHaveValue("191");
  await expect(confirm(page)).toBeEnabled();
  expect(await entries(page)).toEqual([]);
});

test("选图预填 · 粘贴和拖入同一张图只提示重复，不擅自合并", async ({ page }) => {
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
  await expect(rows(page)).toHaveCount(2);
  await expect(confirm(page)).toBeEnabled();
  await drop(false);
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
  await by(page,"移除熟米饭").click();
  await expect(confirm(page)).toBeEnabled();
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
