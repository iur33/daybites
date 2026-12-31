import { useEffect, useState, type FormEvent } from "react";
import { ChevronRight, SlidersHorizontal } from "lucide-react";
import { siteModelApi } from "@/client/api";
import { providerLabel, providerOptions, voiceLabels, type ModelProvider, type SiteModelInfo, type SiteServices } from "@/lib/site-model";
import { Sheet } from "../ui";
import styles from "./SiteModel.module.css";

function services(info: SiteModelInfo): SiteServices {
  return { modelProvider: info.provider, voiceProviders: info.voiceProviders };
}

export function SiteModel({ changed }: { changed: (value: SiteServices) => void }) {
  const [info, setInfo] = useState<SiteModelInfo>();
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const [open, setOpen] = useState(false);
  const [notice, setNotice] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    siteModelApi.read(controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setInfo(result);
      changed(services(result));
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    });
    return () => controller.abort();
  }, [retry, changed]);

  if (failed) return <button type="button" className="secondary" onClick={() => {
    setFailed(false); setRetry(n => n + 1);
  }}>模型配置读取失败，点击重试</button>;
  if (!info) return <small>正在读取模型配置…</small>;
  return <>
    <button type="button" className={styles.entry} aria-haspopup="dialog" aria-label="配置我的模型"
      onClick={() => { setNotice(""); setOpen(true); }}>
      <SlidersHorizontal size={20} aria-hidden />
      <span>
        <strong>配置我的模型</strong>
        <small>{info.enabled ? providerLabel(info.provider) + " · " + info.model
          : info.source === "saved" ? "无法解密已保存的配置" : "暂未启用智能识别"}</small>
      </span>
      <ChevronRight size={18} aria-hidden />
    </button>
    {notice && <small role="status">{notice}</small>}
    {open && <ModelEditor info={info} close={() => setOpen(false)} saved={next => {
      setOpen(false);
      setInfo(next);
      changed(services(next));
      setNotice(next.enabled ? "已启用本站模型，首次识别时将使用新配置。" : "已清除本站密钥，智能识别已关闭。");
    }} />}
  </>;
}

function ModelEditor({ info, close, saved }: {
  info: SiteModelInfo; close: () => void; saved: (next: SiteModelInfo) => void;
}) {
  const [provider, setProvider] = useState<ModelProvider | "">(info.provider ?? "");
  const voice = voiceLabels(services(info));
  const secure = location.protocol === "https:" || ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function update(request: () => Promise<SiteModelInfo>) {
    setBusy(true);
    setError("");
    try {
      saved(await request());
    } catch (e) {
      setError(e instanceof Error && e.name !== "TimeoutError" ? e.message : "请求未完成，请刷新后核对配置。");
      setBusy(false);
    }
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!provider || !secure) return;
    const form = new FormData(event.currentTarget);
    const model = String(form.get("model")).trim();
    const key = String(form.get("apiKey")).trim();
    if (!/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$/.test(model)) {
      setError("模型名应以字母或数字开头，可包含点、下划线、冒号、斜杠和短横线。");
      return;
    }
    if (!/^[!-~]{1,1024}$/.test(key)) {
      setError("请检查 API Key，去掉空格或换行。");
      return;
    }
    void update(() => siteModelApi.save(provider, model, key));
  }
  return <Sheet title="配置我的模型" close={close} busy={busy} error={error}>
    {info.source === "environment" ? <div className="stack">
      <strong className={styles.current}>{info.enabled ? providerLabel(info.provider) + " · " + info.model : "模型识别已关闭"}</strong>
      {info.invalidEnvironment && <p role="alert">服务器模型配置不完整或格式有误，请检查服务商、模型名和该服务商对应的密钥。</p>}
      <p>此站点由服务器环境变量管理。要在这里配置模型，请部署者先取消服务器的 DAYBITES_PY_LIVE 设置并重启后端。</p>
    </div> : !secure ? (
      <p role="alert">为了保护密钥，请通过 HTTPS 或在服务器本机通过 localhost 打开设置。</p>
    ) : <form className="stack" method="post" onSubmit={submit} autoComplete="off">
      {info.source === "saved" && !info.enabled &&
        <p role="alert">已保存的密钥无法读取。可先恢复服务器凭据文件或加密密钥并重启后端，也可以在这里重新填写。</p>}
      <p>全站成员共用这套模型，费用由密钥持有人承担。图文和相关记录会发给所选服务商。</p>
      <label className={styles.provider}>服务商
        <select required value={provider} onChange={event => {
          setProvider(event.target.value as ModelProvider); setError("");
        }}>
          <option value="" disabled>请选择服务商</option>
          {providerOptions(info).map(id => <option key={id} value={id}>{providerLabel(id)}</option>)}
        </select>
      </label>
      <label key={"model-" + provider}>模型名称
        <input name="model" placeholder="填写服务商提供的模型 ID" required maxLength={160}
          autoCapitalize="none" spellCheck={false} defaultValue={provider === info.provider ? info.model : ""} />
      </label>
      <label key={"key-" + provider}>API Key
        <input name="apiKey" type="password" disabled={!provider} required maxLength={1024} autoComplete="new-password"
          autoCapitalize="none" spellCheck={false} placeholder="输入所选服务商的密钥" />
      </label>
      <small>密钥加密保存在本站服务器，每次修改都需重新填写。请选用支持工具调用的模型，识别照片还需要视觉能力。
        {provider && (provider === info.provider && voice.length > 0 ? "语音转写由 " + voice.join(" 或 ") + " 提供。" : "当前选择未启用语音转写。")}
      </small>
      <button type="submit" className="primary" disabled={!provider || busy}>{busy ? "处理中…" : "保存并启用"}</button>
      {info.source === "saved" && <button type="button" className="danger" onClick={() => {
        if (confirm("清除已保存的密钥并关闭全站智能识别？已记入的账本会保留。")) void update(siteModelApi.clear);
      }}>清除配置并关闭识别</button>}
    </form>}
  </Sheet>;
}
