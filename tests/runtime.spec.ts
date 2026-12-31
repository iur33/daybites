import { test, expect, type Page } from "@playwright/test";
import { localDay } from "../src/lib/meal-date";
import "./editable-draft";

const by = (page:Page,name:string)=>page.getByRole("button",{name,exact:true});
const input=(page:Page)=>page.getByLabel("记餐输入框");
const ticket=(page:Page)=>page.locator(".ticket");
const approve=(page:Page)=>ticket(page).locator(".confirm");
const routed=process.env.DAYBITES_TEST_POLICY?.includes("routing");
async function start(page:Page,id:number,width=390){
  await page.setViewportSize({width,height:width>600?920:844});
  await page.goto("/");
  await page.getByLabel("邀请码").fill("daybites-local-test-only-"+id);
  await by(page,"进入食迹").click();
  await expect(input(page)).toBeEnabled();
}
async function send(page:Page,text:string){
  await input(page).fill(text);
  await by(page,"发送").click();
}
async function foods(page:Page){
  return (await (await page.request.get("/api/ledger?day="+localDay())).json()).entries;
}
async function fits(page:Page){
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
}
async function photo(page:Page){
  const file=await page.screenshot({type:"jpeg",clip:{x:4,y:4,width:50,height:50}});
  await page.getByLabel("选择图片").setInputFiles({name:"fixture.jpg",buffer:file,mimeType:"image/jpeg"});
  await expect(page.getByLabel("移除照片")).toBeVisible();
  await input(page).fill("刚刚这一份的餐后剩余");
  await by(page,"发送").click();
}

test("模型草稿刷新后恢复，明确说明餐后剩余才生成改账预览，文字确认只写一次",async({page})=>{
  const posted:string[]=[];
  page.on("request",req=>{if(req.method()==="POST")posted.push(new URL(req.url()).pathname)});
  await start(page,0);
  await send(page,"今天晚餐双椒鸡捞面");
  await expect(approve(page)).toBeEnabled();
  await expect(ticket(page)).toContainText("双椒鸡捞面");
  expect(await foods(page)).toHaveLength(0);
  await page.reload();
  await expect(approve(page)).toBeEnabled();
  await approve(page).click();
  await expect(page.locator(".stream")).toContainText("已记入");
  await photo(page);
  const preview=page.getByLabel("修改预览");
  await expect(preview).toContainText("300 g");
  await expect(by(page,"确认修改")).toBeEnabled();
  await fits(page);
  expect((await foods(page))[0].amount).toBe(400);
  await send(page,"确认，直接改");
  await expect(page.locator(".stream")).toContainText("已确认修改");
  await expect(preview).toHaveCount(0);
  await expect(page.locator(".stream article")).toHaveCount(4);
  expect((await foods(page)).map((e:{amount:number})=>e.amount)).toEqual([300]);
  expect(posted.filter(url=>url.endsWith("/confirm"))).toHaveLength(2);
  expect(posted.filter(url=>url==="/api/v2/turns")).toHaveLength(2);
  expect(posted).not.toContain("/api/ledger");
  expect(posted).not.toContain("/api/chat-day");
});

test("手工改量后只提交最新版，重复提醒和放弃可用",async({page})=>{
  await start(page,1,320);
  await send(page,"今天午餐米饭100克");
  await expect(approve(page)).toBeEnabled();
  const amount=ticket(page).locator("input").first();
  await amount.fill("150");
  await amount.blur();
  await expect(approve(page)).toBeEnabled();
  await fits(page);
  await approve(page).click();
  await expect(ticket(page)).toHaveCount(0);
  expect((await foods(page))[0].amount).toBe(150);
  await send(page,"今天午餐米饭100克");
  await expect(approve(page)).toBeEnabled();
  await approve(page).click();
  await expect(page.getByRole("dialog")).toContainText("可能重复计入");
  await by(page,"返回修改").click();
  await by(page,"放弃草稿").click();
  await expect(ticket(page)).toHaveCount(0);
  await page.reload();
  await expect(input(page)).toBeEnabled();
  await expect(ticket(page)).toHaveCount(0);
  expect(await foods(page)).toHaveLength(1);
});

test("手机上传后断线重连查询原任务，桌面确认丢包重取回执",async({page})=>{
  await start(page,2,1280);
  const seen:string[]=[];
  page.on("request",r=>{if(r.method()==="POST")seen.push(new URL(r.url()).pathname)});
  const pending=page.waitForResponse("**/api/v2/turns");
  await send(page,"今天晚餐慢速捞面");
  await pending;
  await page.reload();
  await expect(approve(page)).toBeEnabled({timeout:8000});
  await page.route("**/api/v2/tasks/*/confirm",async route=>{
    const answer=await route.fetch();
    expect(answer.ok()).toBe(true);
    await route.abort();
  });
  await approve(page).click();
  await expect(page.locator(".stream")).toContainText("已记入");
  expect(seen.filter(url=>url.endsWith("/confirm"))).toHaveLength(1);
  expect(seen.filter(url=>url.endsWith("/turns"))).toHaveLength(1);
  expect(await foods(page)).toHaveLength(1);
});

test("食品库一盒牛奶单发和模型拆分都保留 200 mL",async({page})=>{
  await start(page,3);
  const products=[
    {name:"暮悠脱脂纯牛奶",aliases:["牛奶"],category:"drink",source:"label",
      basis:{amount:100,unit:"mL",portion:{unit:"盒",size:200},nutrition:{kcal:33.2,protein:3.2,carbs:5,fat:0,sodiumMg:50}}},
    {name:"蛋白粉",aliases:[],category:"supplement",source:"label",
      basis:{amount:100,unit:"g",portion:{unit:"勺",size:30},nutrition:{kcal:378.4,protein:73,carbs:16.2,fat:1.8,sodiumMg:101}}}
  ];
  const seed=await page.request.post("/api/ledger",{headers:{origin:new URL(page.url()).origin},
    data:{kind:"remember",requestId:crypto.randomUUID(),products}});
  expect(seed.ok()).toBe(true);
  await page.reload();
  await send(page,"今天早餐一盒牛奶");
  await expect(approve(page)).toBeEnabled();
  await expect(ticket(page).locator("input").first()).toHaveValue("200");
  await expect(ticket(page)).toContainText("mL");
  await by(page,"放弃草稿").click();
  await expect(ticket(page)).toHaveCount(0);
  await send(page,"2勺蛋白粉一盒牛奶");
  await expect(ticket(page).locator(".item")).toHaveCount(2);
  const dateOptions=page.locator(".date-question button");
  if(await dateOptions.count())await dateOptions.last().click();
  await expect(approve(page)).toBeEnabled();
  await expect(ticket(page)).toContainText("293");
  await expect(ticket(page).locator("input").last()).toHaveValue("200");
  await fits(page);
  await approve(page).click();
  await expect(ticket(page)).toHaveCount(0);
  expect((await foods(page)).map((e:{amount:number})=>e.amount)).toEqual([60,200]);
});

test("插问后只有明确返回或核对卡片才可确认草稿",async({page})=>{
  await start(page,4);
  await send(page,"今天晚餐双椒鸡捞面");
  await expect(approve(page)).toBeEnabled();
  await send(page,"今天吃了什么");
  if(routed){
    await expect(page.locator(".stream")).toContainText("还没有已确认的记录");
    await expect(approve(page)).toBeEnabled();
    await page.reload();
    await expect(approve(page)).toBeEnabled();
    await send(page,"好");
    await expect(page.locator(".bite [role=alert]")).toContainText("确认按钮");
    expect(await foods(page)).toHaveLength(0);
    await approve(page).click();
    await expect(ticket(page)).toHaveCount(0);
    expect(await foods(page)).toHaveLength(1);
    return;
  }
  const waiting=page.locator(".waiting-tasks");
  await expect(waiting).toContainText("1 项待处理");
  await expect(ticket(page)).toHaveCount(0);
  await page.reload();
  await expect(waiting).toBeVisible();
  await send(page,"好");
  await expect(page.locator(".bite [role=alert]")).toContainText("待处理列表");
  expect(await foods(page)).toHaveLength(0);
  await expect(input(page)).not.toBeFocused();
  await input(page).fill("还没发出的补充");
  await waiting.locator("summary").click();
  await waiting.getByRole("button").click();
  await expect(input(page)).toHaveValue("还没发出的补充");
  await expect(input(page)).not.toBeFocused();
  await expect(page.locator(".bite [role=alert]")).toHaveCount(0);
  await expect(approve(page)).toBeVisible();
  await expect(approve(page)).toBeEnabled();
  await approve(page).click();
  await expect(ticket(page)).toHaveCount(0);
  expect(await foods(page)).toHaveLength(1);
});

test("连续改口按原记录计算，授权用语不会提交",async({page})=>{
  test.skip(!process.env.DAYBITES_TEST_POLICY?.includes("continuity"));
  await start(page,5);
  await send(page,"今天晚餐双椒鸡捞面");
  await expect(approve(page)).toBeEnabled();
  await approve(page).click();
  await expect(ticket(page)).toHaveCount(0);
  await photo(page);
  const preview=page.getByLabel("修改预览");
  await expect(preview).toContainText("300 g");
  await send(page,"其实剩了80克");
  await expect(preview).toContainText("320 g");
  await send(page,"给你权限");
  await expect(page.locator(".stream")).toContainText("给你权限");
  await expect(by(page,"确认修改")).toBeEnabled();
  await send(page,"确认，不过改成315克");
  await expect(preview).toContainText("315 g");
  expect((await foods(page))[0].amount).toBe(400);
  await page.reload();
  await expect(by(page,"确认修改")).toBeEnabled();
  await send(page,"确认，直接改");
  await expect(preview).toHaveCount(0);
  expect((await foods(page))[0].amount).toBe(315);
});

test("按天问钠和历史来源一致，区分营养标签和缺项",async({page})=>{
  test.skip(!process.env.DAYBITES_TEST_POLICY?.includes("nutrition"));
  await start(page,6,320);
  const data = {
    kind:"save",requestId:crypto.randomUUID(),day:localDay(),meal:"snack",status:"recorded",
    changes: [
      {entryId:null,food:{name:"示例牛肉面",amount:183,unit:"g",category:"food",weight:"unknown",explicitAmount:true,source:"label",note:"",nutrition:{kcal:641.2,carbs:86.38,protein:18.48,fat:0,sodiumMg:3769.8,fiberG:null}}},
      {entryId:null,food:{name:"汤面",amount:210,unit:"g",category:"food",weight:"unknown",explicitAmount:false,source:"estimate",partialSoup:true,note:"",nutrition:{kcal:251,carbs:42,protein:10,fat:4,sodiumMg:null,fiberG:1.1}}}
    ]
  };
  const seed=await page.request.post("/api/ledger",{headers:{origin:new URL(page.url()).origin},data});
  expect(seed.ok()).toBe(true);
  await page.reload();
  await send(page,"为什么钠这么高，主要来自哪里");
  await expect(page.locator(".stream")).toContainText("3,769.8 mg");
  await page.goto("/lab#ledger");
  const panel=page.locator(".nutrient-sources");
  await panel.locator("summary").click();
  await expect(panel.locator(".source-total")).toContainText("3,769.8 mg");
  await expect(panel).toContainText("1 项缺失");
  await expect(panel).toContainText("未保留原换算基准");
  await expect(panel).toContainText("汤汁摄入不明");
  await fits(page);
  await panel.getByRole("button",{name:"膳食纤维"}).click();
  await expect(panel.locator(".source-total")).toContainText("1.1 g");
  await expect(panel.locator("li").first()).toContainText("汤面");
  await fits(page);
});


test("用可见回执调整日期，刷新后仍能核对并确认",async({page})=>{
  test.skip(!process.env.DAYBITES_TEST_POLICY?.includes("continuity"));
  await start(page,7);
  await send(page,"今天晚餐双椒鸡捞面");
  await expect(approve(page)).toBeEnabled();
  await approve(page).click();
  await expect(ticket(page)).toHaveCount(0);
  await page.reload();
  await expect(input(page)).toBeEnabled();
  const yesterday=new Date();
  yesterday.setDate(yesterday.getDate()-1);
  const day=localDay(yesterday);
  await send(page,"刚才那顿是昨天吃的");
  const preview=page.getByLabel("修改预览");
  await expect(preview).toContainText(day);
  await expect(by(page,"确认修改")).toBeEnabled();
  await page.reload();
  await expect(preview).toContainText(day);
  await by(page,"确认修改").click();
  await expect(preview).toHaveCount(0);
  const target=await page.request.get("/api/ledger?day="+day);
  expect((await target.json()).entries.filter((e:{day:string})=>e.day===day)).toHaveLength(1);
  await fits(page);
});


test("首次同步失败不切到旧写入，重新连接后可继续原预览",async({page})=>{
  const posts:string[]=[];
  page.on("request",r=>{if(r.method()==="POST")posts.push(new URL(r.url()).pathname)});
  await start(page,8);
  await send(page,"今天晚餐双椒鸡捞面");
  await expect(approve(page)).toBeEnabled();
  await page.route("**/api/chat-day?day=*",route=>route.abort(),{times:1});
  await page.reload();
  await expect(by(page,"重新连接")).toBeVisible();
  await expect(input(page)).toBeDisabled();
  await by(page,"重新连接").click();
  await expect(approve(page)).toBeEnabled();
  await approve(page).click();
  await expect(ticket(page)).toHaveCount(0);
  expect(await foods(page)).toHaveLength(1);
  expect(posts.filter(url=>url.endsWith("/confirm"))).toHaveLength(1);
  expect(posts).not.toContain("/api/ledger");
  expect(posts).not.toContain("/api/lab");
});

test("首页一键反馈全部对话，重试保留原编号，原图和未发送的文字留在本地", async ({page}) => {
  await start(page,9,320);
  const feedback=by(page,"反馈今日对话");
  await expect(feedback).toBeDisabled();
  await send(page,"今天晚餐双椒鸡捞面");
  await expect(approve(page)).toBeEnabled();
  await approve(page).click();
  await expect(page.locator(".stream")).toContainText("已记入");
  await photo(page);
  await expect(by(page,"确认修改")).toBeEnabled();
  const turns=(await (await page.request.get("/api/chat-day?day="+localDay())).json()).turns;
  expect(turns).toHaveLength(3);
  const pending="未发送的私人备注";
  await input(page).fill(pending);
  const attempts:string[]=[];
  const posts:string[]=[];
  page.on("request",req=>{if(req.method()==="POST")posts.push(new URL(req.url()).pathname)});
  await page.route("**/api/feedback",async route=>{
    attempts.push(route.request().postData() ?? "");
    if(attempts.length===1)await route.fulfill({status:503,body:""});
    else await route.continue();
  });
  await feedback.click();
  await expect(by(page,"已反馈 3 轮")).toBeDisabled();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(input(page)).toHaveValue(pending);
  await expect(by(page,"确认修改")).toBeEnabled();
  expect(posts).toEqual(["/api/feedback","/api/feedback"]);
  const ids=attempts.map(data=>data.match(/name="id"\r\n\r\n([^\r]+)/)?.[1]);
  expect(ids[0]).toBeTruthy();
  expect(ids[1]).toBe(ids[0]);
  for(const data of attempts){
    expect(data).toContain(JSON.stringify(turns.map((turn:{id:string})=>turn.id)));
    expect(data).not.toContain(pending);
    expect(data).not.toContain("filename=");
    expect(data).not.toContain("双椒鸡捞面");
  }
  expect((await foods(page))[0].amount).toBe(400);
  await fits(page);
  await input(page).fill("");
  await by(page,"确认修改").click();
  await expect(page.locator(".stream article")).toHaveCount(4);
  await expect(feedback).toBeEnabled();
});

test("裁剪在本地完成，取消保留原图，发送只包含裁后图片", async({page})=>{
  await start(page,10,320);
  const photoPosts:string[]=[];
  page.on("request", r => { if (r.method()==="POST" && /\/api\/(lab|v2\/turns)$/.test(r.url())) photoPosts.push(r.url()); });
  const file=await page.screenshot({type:"jpeg",clip:{x:0,y:0,width:200,height:100}});
  await page.getByLabel("选择图片").setInputFiles({name:"crop.jpg",buffer:file,mimeType:"image/jpeg"});
  const thumb=page.getByAltText("待发送");
  await expect(thumb).toBeVisible();
  const original=await thumb.getAttribute("src");
  await by(page,"裁剪照片1").click();
  await page.getByLabel("裁掉左边").press("ArrowRight");
  await by(page,"取消").click();
  await expect(thumb).toHaveAttribute("src",original!);
  await by(page,"裁剪照片1").click();
  await page.getByLabel("裁掉左边").press("End");
  await by(page,"应用裁剪").click();
  await expect(thumb).not.toHaveAttribute("src",original!);
  await expect.poll(()=>thumb.evaluate((i:HTMLImageElement)=>i.naturalWidth/i.naturalHeight)).toBeCloseTo(0.1);
  await fits(page);
  await page.waitForTimeout(1400);
  expect(photoPosts).toHaveLength(0);
  // Inspect the outgoing FormData before the browser serializes file parts.
  await page.evaluate(()=>{
    const originalFetch=window.fetch;
    window.fetch=async (input,init)=>{
      if(init?.body instanceof FormData){
        const files=[...init.body.values()].filter((v):v is File=>v instanceof File);
        if(files.length){
          const img=new Image();
          img.src=URL.createObjectURL(files[0]);
          await img.decode();
          document.body.dataset.upload=JSON.stringify([files.length,img.naturalWidth/img.naturalHeight]);
          URL.revokeObjectURL(img.src);
        }
      }
      return originalFetch(input,init);
    };
  });
  await by(page,"发送").click();
  await expect(page.locator("body")).toHaveAttribute("data-upload","[1,0.1]");
});

test("合餐只改占比，刷新后分数仍按同一整单计算",async({page})=>{
  test.skip(!process.env.DAYBITES_TEST_POLICY?.includes("evidence"));
  await start(page,11,320);
  await send(page,"按整单的20%逐项估算");
  await expect(page.locator(".stream")).toContainText("个人约 240 kcal");
  await page.reload();
  await expect(page.locator(".stream")).toContainText("个人约 240 kcal");
  await send(page,"改成1/6~1/5");
  await expect(page.locator(".stream")).toContainText("个人约 200–240 kcal");
  await send(page,"那按17%呢");
  await expect(page.locator(".stream")).toContainText("个人约 204 kcal");
  expect(await foods(page)).toHaveLength(0);
  await fits(page);
});

test("同名菜吃了一半先选餐次，再预览",async({page})=>{
  test.skip(!process.env.DAYBITES_TEST_POLICY?.includes("continuity"));
  await start(page,12,320);
  for(const meal of ["午餐","晚餐"]){
    await send(page,"今天"+meal+"双椒鸡捞面");
    await expect(approve(page)).toBeEnabled();
    await approve(page).click();
    await expect(ticket(page)).toHaveCount(0);
  }
  await send(page,"双椒鸡捞面只吃了一半");
  await expect(page.locator(".stream")).toContainText("要调整哪一份");
  if (routed) {
    await page.reload();
    const choices = page.getByRole("group", {name:"选择修改对象"});
    await expect(choices.getByRole("button")).toHaveCount(2);
    expect(await choices.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    await choices.getByRole("button",{name:/午餐.*400 g/}).click();
    await expect(choices).toHaveCount(0);
  } else await send(page,"午餐");
  await expect(page.getByLabel("修改预览")).toContainText("200 g");
  expect((await foods(page)).map((f:{amount:number})=>f.amount)).toEqual([400,400]);
});

test("改账只补缺失的菜名和克数，确认前不写入",async({page})=>{
  test.skip(!process.env.DAYBITES_TEST_POLICY?.includes("continuity"));
  await start(page,13);
  await send(page,"今天午餐双椒鸡捞面");
  await expect(approve(page)).toBeEnabled();
  await approve(page).click();
  await expect(ticket(page)).toHaveCount(0);
  await send(page,"帮我改一下");
  await expect(page.locator(".stream")).toContainText("想改成多少克");
  await send(page,"280克");
  await expect(page.getByLabel("修改预览")).toContainText("280 g");
  expect((await foods(page))[0].amount).toBe(400);
});

async function seedNoodles(page: Page,id:number){
  await start(page,id);
  await send(page,"今天午餐双椒鸡捞面");
  await expect(approve(page)).toBeEnabled();
  await approve(page).click();
  await expect(ticket(page)).toHaveCount(0);
  expect((await foods(page))[0].amount).toBe(400);
}

test("礼貌请求保留修改能力，试算不给预览，取消后刷新不复活",async({page})=>{
  test.skip(!routed);
  await seedNoodles(page,14);
  const summary:string[]=[];
  await page.exposeFunction("trackRoute",(stage:string)=>summary.push(stage));
  await page.evaluate(()=>window.addEventListener("daybites:route", e=>{
    void (window as unknown as {trackRoute:(s:string)=>Promise<void>}).trackRoute((e as CustomEvent<string>).detail);
  }));
  const preview=page.getByLabel("修改预览");
  await send(page,"先别动账本，我在考虑把午餐双椒鸡捞面调到280克");
  await expect(page.locator(".stream")).toContainText(/账本(?:未变|没有改动)/);
  await expect(preview).toHaveCount(0);
  await send(page,"能不能把午餐双椒鸡捞面调到280克？");
  await expect(preview).toContainText("280 g");
  await expect(by(page,"确认修改")).toBeEnabled();
  await send(page,"算了别动了");
  await expect(preview).toHaveCount(0);
  await expect.poll(()=>summary).toContain("cancel");
  expect(summary).toContain("presented");
  expect(summary).toContain("fresh");
  await page.reload();
  await expect(input(page)).toBeEnabled();
  await expect(preview).toHaveCount(0);
  expect((await foods(page))[0].amount).toBe(400);
});

test("配料追问中插问并刷新，口语回答只替换原菜",async({page})=>{
  test.skip(!routed);
  await seedNoodles(page,15);
  await send(page,"午餐双椒鸡捞面里有鸡蛋，之前漏算了");
  const stream=page.locator(".stream");
  await expect(stream).toContainText("鸡蛋已包括");
  await send(page,"如果多吃10克，热量差多少？");
  await expect(stream).toContainText("只试算");
  await expect(page.getByLabel("修改预览")).toHaveCount(0);
  await page.reload();
  await expect(stream).toContainText("鸡蛋已包括");
  await send(page,"连蛋在内，就在原来的400克里，对吧？");
  await expect(page.getByLabel("修改预览")).toContainText("双椒鸡蛋捞面");
  await expect(by(page,"确认修改")).toBeEnabled();
  expect((await foods(page))[0].name).toBe("双椒鸡捞面");
  await by(page,"确认修改").click();
  await expect(page.getByLabel("修改预览")).toHaveCount(0);
  expect((await foods(page)).map((f:{name:string,amount:number})=>[f.name,f.amount])).toEqual([["双椒鸡蛋捞面",400]]);
  await fits(page);
});

test("同名草稿与已入账先选范围，刷新后保留原克数要求",async({page})=>{
  test.skip(!routed);
  await seedNoodles(page,16);
  await send(page,"今天午餐双椒鸡捞面");
  await expect(approve(page)).toBeEnabled();
  await send(page,"双椒鸡捞面调到280克");
  await expect(page.locator(".stream")).toContainText("草稿和已入账");
  await page.reload();
  await expect(ticket(page)).toContainText("双椒鸡捞面");
  await expect(approve(page)).toBeDisabled();
  await by(page,"当前草稿").click();
  await expect(approve(page)).toBeEnabled();
  await expect(ticket(page).locator("input").first()).toHaveValue("280");
  expect((await foods(page))[0].amount).toBe(400);
});

test("修改追问期间换到新一餐，原问题仍可返回",async({page})=>{
  test.skip(!routed);
  await seedNoodles(page,17);
  await send(page,"午餐双椒鸡捞面里有鸡蛋，之前漏算了");
  await expect(page.locator(".stream")).toContainText("鸡蛋已包括");
  await send(page,"晚餐喝了一盒牛奶");
  await expect(ticket(page)).toContainText("牛奶");
  await expect(page.locator(".waiting-tasks")).toContainText("1 项待处理");
  expect(await foods(page)).toHaveLength(1);
  await fits(page);
});

test("官方申请链接直达表单，仅打开一次，保留其他参数", async ({ page }) => {
  await page.route("**/api/registration", route => route.fulfill({ json: { registrationMode: "approval" } }));
  await page.goto("/?ref=demo&apply=1");
  await expect(page.getByRole("dialog", { name: "申请注册" })).toBeVisible();
  await expect(page.getByRole("link", { name: "申请使用食迹官方版" })).toHaveCount(0);
  await by(page, "关闭").click();
  await expect(page).toHaveURL(/\/\?ref=demo$/);
  await page.reload();
  await expect(by(page, "申请注册")).toBeVisible();
  await expect(page.getByRole("dialog", { name: "申请注册" })).toHaveCount(0);
});

test("本站申请、批准、退出与普通账号重登", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("link", { name: "申请使用食迹官方版" })).toBeVisible();
  await by(page,"申请本站账号").click();
  await page.getByLabel("昵称",{exact:true}).fill("测试新成员");
  await page.getByLabel("申请说明").fill("申请试用");
  await by(page,"提交申请").click();
  const code = await page.getByRole("dialog").locator("code").innerText();
  page.once("dialog",dialog => dialog.accept());
  await by(page,"返回登录").click();
  await start(page,18);
  await page.getByRole("link", {name:"我的",exact:true}).click();
  await by(page,"注册审批与成员名单").click();
  await by(page,"通过申请").click();
  await expect(page.getByText("暂无待处理申请")).toBeVisible();
  await page.reload();
  await page.getByRole("link", {name:"我的",exact:true}).click();
  await by(page,"退出登录").click();
  await by(page,"确认退出").click();
  await expect(by(page,"申请本站账号")).toBeVisible();
  await page.getByLabel("邀请码").fill(code);
  await by(page,"进入食迹").click();
  await page.getByRole("link", {name:"我的",exact:true}).click();
  await expect(by(page,"退出登录")).toBeVisible();
  await expect(by(page,"注册审批与成员名单")).toHaveCount(0);
  await expect(by(page,"配置我的模型")).toHaveCount(0);
});
