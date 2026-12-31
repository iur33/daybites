import type { ModelProvider, SiteModelInfo } from "@/lib/site-model";
import { withDeadline } from "./request-deadline";
import type { Account, AnalysisRequest, JournalApi, Photos } from "@/lib/contracts";
import { DuplicateWarning } from "@/lib/meal-duplicates";
import { LedgerError } from "@/lib/errors";

async function send<T>(path: string, init?: RequestInit, timeout = 90_000): Promise<T> {
  return withDeadline(timeout, async signal => {
    let response: Response;
    try {
      response = await fetch("/api/" + path, { cache: "no-store", ...init, signal });
    } catch {
      throw new LedgerError("连接中断，请检查网络后重试。", 0);
    }
    const result = await response.json().catch(() => null);
    if (!result && response.ok) throw new LedgerError("连接中断，请检查网络后重试。", 0);
    if (response.status === 409 && Array.isArray(result?.duplicates) && typeof result.token === "string")
      throw new DuplicateWarning(result.duplicates, result.token);
    if (!response.ok || !result) throw new LedgerError(result?.error ?? "服务暂时不可用，请重试。", response.status);
    return result as T;
  }, init?.signal);
}

const post = (body: unknown) => ({
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
});

export const siteModelApi = {
  read: (signal: AbortSignal) => send<SiteModelInfo>("site-model", { signal }, 12_000),
  save: (provider: ModelProvider, model: string, apiKey: string) =>
    send<SiteModelInfo>("site-model", { ...post({ provider, model, apiKey }), method: "PUT", redirect: "error" }, 12_000),
  clear: () => send<SiteModelInfo>("site-model", { method: "DELETE" }, 12_000),
};

async function analyze<T extends object>(input: AnalysisRequest | { mode: "label"; text: string }, photos: Photos): Promise<T> {
  const body = new FormData();
  for (const [key, value] of Object.entries(input)) {
    if (value !== undefined) body.append(key, typeof value === "string" ? value : JSON.stringify(value));
  }
  photos.forEach((file, index) => body.append("photos", file, `photo-${index + 1}.jpg`));
  type Reply = T | { jobId: string };
  let reply = await send<Reply>("analyze", {
    method: "POST", body, headers: { Prefer: "respond-async" },
  });
  const until = Date.now() + 360_000;
  let failures = 0;
  while ("jobId" in reply) {
    if (Date.now() >= until) throw new LedgerError("智能分析超时，输入已保留，请稍后重试。", 502);
    try {
      // Only retry the read. Never resubmit photos or reserve another analysis.
      reply = await send<Reply>("analyze", { headers: { "X-DayBites-Job": reply.jobId } }, 25_000);
      failures = 0;
    } catch (err) {
      if (!(err instanceof LedgerError) || err.status !== 0 || ++failures > 3) throw err;
      await new Promise(resolve => setTimeout(resolve, failures * 1000));
    }
  }
  return reply;
}

export const httpApi: JournalApi = {
  async session() { return (await send<{ account: Account | null }>("session")).account; },
  async login(code) { return (await send<{ account: Account }>("session", post({ code }))).account; },
  async logout() { await send("session", { method: "DELETE" }); },
  history: month => send("history?month=" + encodeURIComponent(month)),
  read: day => send("ledger?day=" + encodeURIComponent(day), { headers: { "X-DayBites-Runtime":"2" } }),
  write: (day, mutation) => send("ledger?day=" + encodeURIComponent(day), { ...post(mutation), headers: { "Content-Type":"application/json", "X-DayBites-Runtime":"2" } }),
  analyze: (input, photos) => analyze(input, photos),
  scanLabel: (text, photos) => analyze({ mode: "label", text }, photos),
};

export async function submitFeedback(body: FormData) {
  // /feedback deduplicates by account and request id, including attachments.
  const submit = () => send<{ ok: true }>("feedback", { method: "POST", body });
  try { return await submit(); }
  catch (error) {
    // A local confirmation can still be syncing to chat-day when feedback is tapped.
    if (!(error instanceof LedgerError) || !body.get("id") ||
      !([0,502,503,504].includes(error.status) || (body.has("turnIds") && error.status === 409))) throw error;
    await new Promise(resolve => setTimeout(resolve, 800));
    return submit();
  }
}
