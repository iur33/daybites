"use client";
import { EstimateOptions, Feedback, Contribution } from "./AccountOptions";
import { defaultEstimates } from "@/lib/estimate-settings";
import { Sheet } from "@/components/ui";
import { HelpDialog } from "./HelpDialog";

import { useEffect, useRef, useState } from "react";
import {
  House,
  BookOpen,
  Apple,
  UserRound,
  CircleUserRound,
  RefreshCw,
} from "lucide-react";
import { workspaceApi } from "@/client/workspace-api";
import { httpApi } from "@/client/api";
import { useJournal } from "@/client/use-journal";
import { Calendar, DailyFoods } from "@/components/journal/History";
import { useLocalDay } from "@/client/use-local-day";
import { offsetDay, type LedgerView } from "@/lib/journal";
import { DishLibrary } from "./DishLibrary";
import { FoodLibrary } from "@/components/settings/FoodLibrary";
import { GoalEditor } from "./GoalEditor";
import { SiteModel } from "@/components/settings/SiteModel";
import { servicesFor, type SiteServices } from "@/lib/site-model";
import { Members } from "@/components/settings/Registration";
import { Login } from "@/components/settings/Panels";
import type { Action, Account, JournalApi } from "@/lib/contracts";
import Chat from "./Chat";
import SmartImport from "./SmartImport";
import "./navigation.css";

const tabs = [
  ["home", "主页", House],
  ["ledger", "账本", BookOpen],
  ["library", "食品库", Apple],
  ["account", "我的", UserRound],
] as const;
type Tab = (typeof tabs)[number][0];

function LedgerCalendar({ api }: { api: JournalApi }) {
  const today = useLocalDay();
  const [selected, select] = useState("");
  const day = selected && selected <= today ? selected : today;
  const [view, setView] = useState<LedgerView>();
  const [error, setError] = useState(false);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let current = true;
    setError(false);
    api.read(day).then(result => {
      if (current) setView(result);
    }).catch(() => { if (current) setError(true); });
    return () => { current = false; };
  }, [api, day, retry]);
  return <main className="container">
    <div className="spread day-bar">
      <h1>饮食日历</h1>
      <div className="row">
        <button className="secondary compact" onClick={() => select(offsetDay(today,-1))}>昨天</button>
        <button className="secondary compact" onClick={() => select("")}>回到今天</button>
      </div>
    </div>
    <div className="history-layout">
      <Calendar revision={null} day={day} today={today} load={api.history} select={select} />
      {error ? <button onClick={() => setRetry(n=>n+1)}>读取失败，点此重试</button>
        : view?.day === day ? <DailyFoods view={view} /> : <p>正在读取…</p>}
    </div>
  </main>;
}

function AccountRefresh({ id, update, setServices }: {
  setServices: (value: SiteServices) => void;
  id: string;
  update: (quota: Account["quota"]) => void;
}) {
  const [state, setState] = useState<"idle" | "busy" | "done" | "error">("idle");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let alive = true;
    let pending = false;
    let reset: ReturnType<typeof setTimeout> | undefined;
    async function refresh(manual = false) {
      if (pending || (!manual && document.hidden)) return;
      pending = true;
      const user = await httpApi.session().catch(() => null);
      pending = false;
      if (!alive) return;
      const valid = user?.id === id && !!user.quota;
      if (valid) {
        update(user.quota);
        if (user.modelProvider !== undefined) setServices(servicesFor(user));
      }
      if (manual || valid) {
        setState(!manual ? "idle" : valid ? "done" : "error");
        if (manual && valid) reset = setTimeout(() => setState("idle"), 1800);
      }
    }
    const auto = () => void refresh();
    void refresh(attempt > 0);
    const timer = setInterval(auto, 60000);
    window.addEventListener("focus", auto);
    return () => {
      alive = false;
      clearTimeout(reset);
      clearInterval(timer);
      window.removeEventListener("focus", auto);
    };
  }, [id, attempt, update, setServices]);
  return <button type="button" className="account-refresh" aria-label="刷新账户用量"
    aria-busy={state === "busy"} disabled={state === "busy"}
    onClick={() => { setState("busy"); setAttempt(n => n + 1); }}>
    <RefreshCw size={16} aria-hidden />
    <span aria-live="polite">{{ idle: "刷新", busy: "刷新中", done: "已刷新", error: "刷新失败，重试" }[state]}</span>
  </button>;
}

function Usage({ quota }: { quota: Account["quota"] }) {
  if (!quota) return null;
  const meter = quota.tokens;
  return (
    <>
    <div className="account-quota">
      <div className="spread">
        <b>每日智能识别额度</b>
        <strong>{quota.total === null ? "不限次" : quota.total + " 次"}</strong>
      </div>
      {quota.total !== null && (
        <progress
          aria-label="今日已用额度"
          value={Math.min(quota.used, quota.total)}
          max={quota.total}
        />
      )}
      <div className="spread">
        <span>今日已用 {quota.used} 次</span>
        <span>
          {quota.remaining === null
            ? "剩余不限"
            : "剩余 " + quota.remaining + " 次"}
        </span>
      </div>
      <small>
        {quota.extra > 0 && quota.total !== null
          ? "含今日额外 " + quota.extra + " 次。"
          : ""}
        北京时间零点重置。记餐和食品库共用额度，本地匹配不扣次数。
      </small>
    </div>
    {meter && (
      <div className="token-meter">
        <small>
          个人累计 {meter.self.total.toLocaleString("zh-CN")} Token
          <br />
          {meter.since ? "自 " + meter.since + " 起 · " : ""}实际费用以服务商账单为准
          {meter.self.missing > 0 && ` · ${meter.self.missing} 次未返回用量`}
        </small>
        {meter.site && meter.users && (
          <details>
            <summary>查询 Token 额度用量</summary>
            <table>
              <thead><tr><th>用户</th><th>请求数</th><th>Token</th></tr></thead>
              <tbody>
                {meter.users.map(user => (
                  <tr key={user.name}>
                    <th scope="row">{user.name}</th><td>{user.requests}</td>
                    <td>{user.total.toLocaleString("zh-CN")}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot><tr><th>全站</th><td>{meter.site.requests}</td>
                <td>{meter.site.total.toLocaleString("zh-CN")}</td>
              </tr></tfoot>
            </table>
            <small>
              请求数和 Token 仅统计
              {meter.site.since && meter.site.since + " 起"}接口返回的用量。
              {meter.site.missing > 0 && `另有 ${meter.site.missing} 次未返回用量。`}
            </small>
          </details>
        )}
      </div>
    )}
    </>
  );
}
function Settings({
  tab,
  api,
  services,
  setServices,
}: {
  services: SiteServices;
  setServices: (value: SiteServices) => void;
  api: JournalApi;
  tab: "library" | "account";
}) {
  const { view, account, run, write, error, resetError, busy } =
    useJournal(api);
  const [quota, setQuota] = useState<Account["quota"]>();
  const [logoutOpen, setLogoutOpen] = useState(false);
  const [library,setLibrary]=useState("products");
  const [previous,setPrevious]=useState("");
  const habitInput=useRef<HTMLInputElement>(null);
  const [habit,setHabit]=useState("");
  const [saved, setSaved] = useState("");
  const goalsPanel = useRef<HTMLDetailsElement>(null);
  const estimatePanel = useRef<HTMLDetailsElement>(null);
  function commit(action: Action) {
    setSaved("");
    void run(async () => {
      await write(action);
      if (action.kind === "goals" && goalsPanel.current) goalsPanel.current.open = false;
      if(action.kind==="dish"){
        setSaved(action.op==="edit"?"词表已更新":action.op==="rename"?"菜名已更新":action.op==="forget"?"已移除菜名":action.op==="fix"?"已固定做法":"已取消固定");return;
      }
      if(action.kind==="measure"){setSaved(action.remove?"已删除换算":"已保存换算");return;}
      if(action.kind==="habit"){
        if(!action.remove || previous===action.text){setHabit("");setPrevious("");}
        setSaved(action.remove?"已删除习惯":"已记住习惯");return;
      }
      if (action.kind === "estimateSettings") {
        if (estimatePanel.current) estimatePanel.current.open = false;
        setSaved("估算温度已保存");
        return;
      }
      setSaved(
        action.kind === "goals"
          ? "每日目标已保存"
          : action.kind === "forget"
            ? "已移除食品"
            : "食品已保存",
      );
    });
  }
  return (
    <main className="lab-settings stack">
      {tab === "library" ? <h1>食品库</h1> : (
        <div className="spread">
          <h1>我的</h1>
          {account && !account.local && <AccountRefresh id={account.id} update={setQuota} setServices={setServices} />}
        </div>
      )}
      {error && <p role="alert">{error}</p>}
      {tab === "library" && saved && <p role="status">{saved}</p>}
      {view && account ? (
        <fieldset disabled={busy} className="stack">
          {tab === "library" ? (
            <>
            <div className="dish-tabs">
              {[
                ["products","营养库",view.products?.filter(p=>p.source==="label").length],
                ["dishes","菜名词表",view.dishes?.length],
                ["habits","习惯表",view.habits?.length],
              ].map(([key,label,count])=><button key={key} aria-pressed={library===key}
                onClick={()=>{setSaved("");setLibrary(String(key))}}>{label} · {count??0}</button>)}
            </div>
            {library==="habits" ? <section className="dish-list stack">
              <p className="muted">记下你吃某种食物时的习惯，例如「早餐吃水煮蛋只吃蛋白」「吃牛肉面不喝汤」。本次说明优先。</p>
              <input ref={habitInput} aria-label="饮食习惯" placeholder="例如，吃牛肉面不喝汤" value={habit} maxLength={120} onChange={e=>setHabit(e.target.value)}/>
              <div className="row">
                {previous&&<button className="secondary" onClick={()=>{setPrevious("");setHabit("")}}>取消</button>}
                <button className="primary" disabled={!habit.trim()} onClick={()=>commit({kind:"habit",previous:previous||undefined,text:habit.trim(),remove:false})}>{previous?"保存修改":"记住这条习惯"}</button>
              </div>
              {view.habits?.map(text=><article className="spread" key={text}><span>{text}</span>
                <button className="secondary compact" onClick={()=>{setPrevious(text);setHabit(text);setSaved("");habitInput.current?.focus()}}>修改</button>
                <button className="danger compact" onClick={()=>commit({kind:"habit",text,remove:true})}>删除</button></article>)}
            </section> : library==="dishes" ? <DishLibrary dishes={view.dishes??[]} commit={commit}/> : <>
            <p className="muted">只保存你确认的营养表、官网标准份和食品换算。已保存 {view.measures?.length??0} 条换算。已有同名资料会保留。</p>
            {view.measures?.map(m=><form className="stack" key={JSON.stringify(m)} onSubmit={e=>{
              e.preventDefault();
              const data=new FormData(e.currentTarget);
              commit({kind:"measure",previous:m,value:{...m,scoops:Number(data.get("scoops")),grams:Number(data.get("grams"))},remove:false});
            }}>
              <b>{m.name} · 勺重换算</b>
              <div className="row">
                <input style={{minWidth:0}} required type="number" step="any" min="0.001" max="50000" aria-label="勺数" name="scoops" defaultValue={m.scoops}/>勺 =
                <input style={{minWidth:0}} required type="number" step="any" min="0.001" max="50000" aria-label="克数" name="grams" defaultValue={m.grams}/>克
              </div>
              <div className="row"><button className="secondary compact">保存修改</button>
              <button type="button" className="danger compact" onClick={()=>commit({kind:"measure",previous:m,value:m,remove:true})}>删除换算</button></div>
            </form>)}
            <FoodLibrary
              key={JSON.stringify(view.products)}
              Importer={SmartImport}
              products={view.products?.filter(p=>p.source==="label") ?? []}
              commit={commit}
              run={run}
              resetError={resetError}
            />
            </>}
            {!!view.products?.some(p=>p.source==="estimate")&& <details><summary>手动估算记录</summary>
              <FoodLibrary key={JSON.stringify(view.products)} Importer={SmartImport} products={view.products.filter(p=>p.source==="estimate")} commit={commit} run={run} resetError={resetError}/>
            </details>}
            </>
          ) : (
            <>
              <div className="row account-identity">
                <CircleUserRound size={38} />
                <div className="grow">
                  <small>账号名称</small>
                  <h3>{account.name}</h3>
                </div>
                <HelpDialog privacy services={services.modelProvider === undefined ? servicesFor(account) : services} />
                {!account.local && <button type="button" className="logout-link" aria-haspopup="dialog"
                  onClick={() => { resetError(); setLogoutOpen(true); }}>退出登录</button>}
              </div>
              {logoutOpen && <Sheet title="退出登录？" busy={busy} error={error} close={() => setLogoutOpen(false)}>
                <div className="stack">
                  <p>重新登录需要登录码或原邀请码。未确认的草稿不会保留。</p>
                  <div className="row equal">
                    <button type="button" className="secondary" onClick={() => setLogoutOpen(false)}>取消</button>
                    <button type="button" className="danger" onClick={() => run(async () => {
                      await api.logout();
                      location.replace("/");
                    })}>确认退出</button>
                  </div>
                </div>
              </Sheet>}
              {account.capabilities?.members && <SiteModel changed={setServices} />}
              {account.local ? (
                <p>记录保存在当前站点。</p>
              ) : (
                <Usage quota={quota ?? account.quota} />
              )}
              {account.capabilities?.members && <Members />}
              {account.capabilities?.dataset && <a className="secondary" href="/dataset">管理记餐数据集</a>}
              <details className="account-panel goal-options" ref={goalsPanel}>
                <summary>每日目标</summary>
                <GoalEditor
                  goals={view.goals}
                  save={(goals) => commit({ kind: "goals", goals })}
                />
              </details>
              {saved === "每日目标已保存" && <p role="status">{saved}</p>}
              <details className="account-panel" ref={estimatePanel}>
                <summary>估算温度</summary>
                <EstimateOptions value={view.estimateSettings ?? defaultEstimates}
                  save={settings => commit({ kind: "estimateSettings", settings })} />
              </details>
              {saved === "估算温度已保存" && <p role="status">{saved}</p>}
              {!account.local && <Contribution enabled={!!view.contributionEpoch} wording={!!view.shareWording} />}
              <details className="account-panel">
                <summary>意见反馈</summary>
                <Feedback />
              </details>
            </>
          )}
        </fieldset>
      ) : (
        !error && <p>正在加载…</p>
      )}
    </main>
  );
}

export default function LabShell({ hosted = false }: { hosted?: boolean }) {
  const [api] = useState(() => workspaceApi(httpApi));
  return hosted ? (
    <SignedIn api={api} />
  ) : (
    <Workspace api={api} hosted={false} />
  );
}
function SignedIn({ api }: { api: JournalApi }) {
  const { account, error, busy, initialize } = useJournal(api);
  if (!account)
    return account === undefined && !error ? (
      <main className="center">正在打开食迹…</main>
    ) : (
      <Login error={error} busy={busy} login={initialize} />
    );
  return <Workspace key={account.id} api={api} hosted account={account} />;
}
function Workspace({ hosted, api, account }: { hosted: boolean; api: JournalApi; account?: Account }) {
  const [tab, setTab] = useState<Tab>("home");
  const [services, setServices] = useState(() => servicesFor(account));
  useEffect(() => {
    if (!account || tab === "account") return;
    let active = true;
    async function refreshProvider() {
      const latest = await httpApi.session().catch(() => null);
      if (active && latest && latest.id === account?.id) setServices(servicesFor(latest));
    }
    window.addEventListener("focus", refreshProvider);
    return () => {
      active = false;
      window.removeEventListener("focus", refreshProvider);
    };
  }, [account, tab]);
  useEffect(() => {
    function sync() {
      const hash = location.hash.slice(1);
      setTab(
        hash === "history"
          ? "ledger"
          : (tabs.find(([key]) => key === hash)?.[0] ?? "home"),
      );
      window.scrollTo(0, 0);
    }
    sync();
    window.addEventListener("hashchange", sync);
    // On iOS, cancel only the narrow edge start, leaving controls and pinching alone.
    function guardEdge(e: TouchEvent) {
      if (!e.cancelable || e.touches.length !== 1) return;
      const x = e.touches[0].clientX;
      if (x > 18 && x < window.innerWidth - 18) return;
      if (
        e.target instanceof Element &&
        e.target.closest(
          "input,textarea,button,select,a,label,[contenteditable]",
        )
      )
        return;
      e.preventDefault();
    }
    document.addEventListener("touchstart", guardEdge, { passive: false });
    return () => {
      window.removeEventListener("hashchange", sync);
      document.removeEventListener("touchstart", guardEdge);
    };
  }, []);
  return (
    <div className="lab-shell" data-tab={tab}>
      <div hidden={tab !== "home"}>
        <Chat api={api} hosted={hosted} active={tab === "home"} services={services} canConfigure={account?.capabilities?.members} />
      </div>
      {tab === "ledger" && (
        <LedgerCalendar api={api} />
      )}
      {(tab === "library" || tab === "account") && (
        <Settings api={api} key={tab} tab={tab} services={services} setServices={setServices} />
      )}
      <nav aria-label="主导航" className="lab-nav">
        {tabs.map(([key, label, Icon]) => (
          <a
            key={key}
            href={"#" + key}
            title={label} aria-label={label}
            onClick={(e) => {
              if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
              e.preventDefault();
              window.history.replaceState(window.history.state, "", "#" + key);
              setTab(key);
              window.scrollTo(0, 0);
              if (tab === key && key === "ledger")
                window.dispatchEvent(new Event("hashchange"));
            }}
            aria-current={tab === key ? "page" : undefined}
          >
            <Icon size={24} strokeWidth={2.15} aria-hidden />
            <span>{label}</span>
          </a>
        ))}
      </nav>
    </div>
  );
}
