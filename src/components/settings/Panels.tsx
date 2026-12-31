import { Registration } from "./Registration";
import { useState } from "react";
import { BookOpen, LogOut } from "lucide-react";
import type { Account } from "@/lib/contracts";
import { type Nutrition } from "@/lib/journal";
import { Brand, ErrorNotice } from "../ui";
import { NutritionFields } from "../record/FoodEditor";

export function Login({ login, error, busy }: { login: (code: string) => void; error: string; busy: boolean }) {
  return <main className="center"><div className="login stack">
    <Brand />
    <img src="/art/walk.svg" alt="" width="190" height="138" />
    <h1>打开你的饮食账本</h1>
    <form className="stack" onSubmit={event => { event.preventDefault(); login(String(new FormData(event.currentTarget).get("code"))); }}>
      <label>登录码或邀请码<input required name="code" type="password" placeholder="输入本站登录码或邀请码" autoComplete="current-password" maxLength={128} /></label>
      <ErrorNotice message={error} />
      <button className="primary" disabled={busy}>进入食迹</button>
    </form>
    <Registration />
  </div></main>;
}

export function Profile({ account, enabled, logout, library }: { library: () => void; account: Account; enabled: boolean; logout: () => void }) {
  return <div className="stack">
    <h3>{account.name}</h3>
    <p>{account.local ? "本机预览模式，记录保存在运行食迹的电脑上。本机与已接入的手机共用这本账。" : "使用登录码或原邀请码登录，记录仅对当前账户可见。"}</p>
    <p className="muted">按北京时间归账 · {enabled ? "已开启文字与照片分析" : "可用快捷示例和手动录入"}</p>
    <button className="secondary" onClick={library}><BookOpen size={18} />我的食品库</button>
    {!account.local && <button className="secondary" onClick={logout}><LogOut size={18} />退出登录</button>}
  </div>;
}

export function Goals({ goals, save }: { goals: Nutrition; save: (goals: Nutrition) => void }) {
  const [draft, setDraft] = useState(goals);
  return <form className="stack" onSubmit={event => { event.preventDefault(); save(draft); }}>
    <p className="muted">所有日期共用，留空表示不设目标。</p>
    <NutritionFields value={draft} onChange={setDraft} placeholder="未设置" />
    <button className="primary">保存目标</button>
  </form>;
}
