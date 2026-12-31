import type { Turn } from "@/lib/chat-window";
import type { DayChange } from "@/lib/day-chat";
import { LedgerError } from "@/lib/errors";
import type { Food, Meal, Product } from "@/lib/journal";
import type { DuplicatePair } from "@/lib/meal-duplicates";
import { withDeadline } from "./request-deadline";
import { requestId } from "./request-id";

export type Capabilities = {
  protocol: 2;
  features?: string[];
  kinds: string[];
  commit: boolean;
  review: boolean;
  scope: string;
};
export type Contribution = {
  epoch: string; text: string; corrections?: string[]; manualEdits?: string[];
  hasImages: boolean; corrected: boolean; usedModel: boolean;
};
export type DraftSpec = {
  day: string; meal: Meal; foods: Food[]; choices: { name: string; fix: boolean }[]; sample?: Contribution;
};
export type SummaryRow = Pick<Food, "amount" | "unit" | "name" | "nutrition" | "note"> & { day: string; meal: Meal };
export type TaskDisplay = {
  photoDraft?: boolean;
  photoSeen?: boolean;
  routingVersion?: 1;
  preserveTask?: boolean;
  heldDraft?: Pick<DraftSpec, "day" | "meal" | "foods" | "choices">;
  originalDraft?: Pick<DraftSpec, "day" | "meal" | "foods" | "choices">;
  operation?: "save" | "edit";
  action?: "keep" | "update" | "clear";
  exchange?: Turn;
  reply: string;
  question?: { title: string; options: string[] };
  editChoices?: "scope" | string[];
  mealFrom?: Meal;
  foods?: Food[];
  day?: string;
  meal?: Meal;
  choices?: DraftSpec["choices"];
  duplicates?: DuplicatePair[];
  rows?: { before: SummaryRow | null; after: SummaryRow | null }[];
  affectedDays?: string[];
  offers?: Product[];
  habit?: string;
  photoText?: string;
  photoTurn?: string;
};
export type Proposal = {
  proposalId: string; revision: number; expectedVersion: number; displayDigest: string;
};
export type RuntimeTask = {
  taskId: string; version: number; turnId: string;
  status: "received" | "planning" | "executing" | "verifying" | "waiting_input" | "awaiting_confirmation" |
    "conflict" | "failed" | "completed" | "cancelled" | "interrupted" | "expired";
  stage?: string;
  error?: string;
  allowedActions: string[];
  result: {
    kind?: "answer" | "proposal" | "question" | "error" | "conflict" | "receipt" | "cancelled";
    display?: TaskDisplay;
    proposal?: Proposal;
    code?: string;
  };
};
export type Shown = Proposal & { presentationId: string; requestId: string };
export type TaskList = { focus?: string; tasks: RuntimeTask[]; previousPending?: boolean };

export const versionHeader = { "X-DayBites-Runtime": "2" };
export const running = (t: RuntimeTask) => ["received","planning","executing","verifying"].includes(t.status);
const root = "/api/v2/";
const route = (t: RuntimeTask) => "tasks/" + encodeURIComponent(t.taskId);

function parent(t?: RuntimeTask) {
  return t ? { taskId: t.taskId, expectedVersion: t.version } : {};
}
export class TaskError extends LedgerError {
  constructor(message: string, status: number, readonly code?: string) {
    super(message, status);
  }
}
const stages: Record<string,string> = {
  prepare: "正在核对记录", mealPlan: "正在拆分食物", meal: "正在估算", photoReview: "正在复查原图",
  revision: "正在核对修改", verifyLabel: "正在核对营养表", supplement: "正在补充营养数据",
  audit: "正在复核", split: "正在核对餐次",
};

export class TaskApi {
  constructor(readonly day: string, readonly scope: string) {}

  private async request<T>(path: string, body?: object, stop?: AbortSignal): Promise<T> {
    const form = body instanceof FormData;
    try {
      return await withDeadline(form ? 35000 : 12500, async signal => {
        const response = await fetch(root + path, {
          method: body ? "POST" : "GET", signal, cache: "no-store",
          headers: {
            ...versionHeader, "X-DayBites-Scope": this.scope,
            ...(form ? { Prefer: "respond-async" } : body ? { "Content-Type":"application/json" } : {}),
          },
          body: form ? body : body ? JSON.stringify(body) : undefined,
        });
        const data = await response.json().catch(() => null);
        if (!data || !response.ok) {
          throw new TaskError(data?.error || "服务暂时不可用，请重新连接。", response.status, data?.code ?? data?.result?.code);
        }
        return data as T;
      },stop);
    } catch (e) {
      if (e instanceof LedgerError || stop?.aborted) throw e;
      throw new TaskError("连接中断，重新连接后可查看进度。", 0);
    }
  }

  active() {
    return this.request<TaskList>("tasks?day=" + encodeURIComponent(this.day));
  }
  read(t: RuntimeTask, signal?: AbortSignal) {
    return this.request<RuntimeTask>(route(t),undefined,signal);
  }
  private find(key: string, signal?: AbortSignal) {
    return this.request<RuntimeTask>("turns/" + encodeURIComponent(key),undefined,signal);
  }
  private async once(path: string, data: object, key: string, signal?: AbortSignal) {
    try {
      return await this.request<RuntimeTask>(path,data,signal);
    } catch (e) {
      if (!(e instanceof LedgerError) || (e.status > 0 && e.status < 500)) throw e;
      // A lost POST response is ambiguous. Only repeat a lookup, never the upload.
      for (const delay of [200,600,1200]) {
        await new Promise(resolve=>setTimeout(resolve,delay));
        try { return await this.find(key,signal); }
        catch (err) {
          if (!(err instanceof LedgerError) || ![404,0,502,503,504].includes(err.status)) throw err;
        }
      }
      throw e;
    }
  }
  async wait(initial: RuntimeTask, progress: (stage:string)=>void, signal?: AbortSignal) {
    let task=initial, errors=0;
    const until=Date.now()+103000;
    while(running(task)) {
      if (Date.now()>=until) throw new TaskError("等待超时，重新打开可查看处理结果。",0);
      progress(stages[task.stage ?? "prepare"] ?? "正在处理");
      await new Promise(resolve=>setTimeout(resolve,errors ? 1000 : 500));
      try {
        const latest=await this.read(task,signal);
        if (latest.turnId!==initial.turnId) throw new TaskError("这项操作已在其他页面更新，请重新打开。",409);
        task=latest; errors=0;
      } catch (e) {
        if (!(e instanceof LedgerError) || ![0,502,503,504].includes(e.status) || ++errors>3) throw e;
      }
    }
    if (task.result.kind==="error" || task.status==="cancelled") {
      throw new TaskError(task.error ?? "操作已取消。",409,task.result.code);
    }
    return task;
  }

  async recognize(form: FormData, previous: RuntimeTask | undefined, signal: AbortSignal, progress: (stage:string)=>void) {
    const key=requestId();
    form.set("clientTurnId",key);
    form.set("kind","meal");
    form.set("routingClient","1");
    form.set("windowDay",this.day);
    for(const [name,value] of Object.entries(parent(previous))) form.set(name,String(value));
    let accepted: RuntimeTask|undefined;
    try {
      accepted=await this.once("turns",form,key,signal);
      return await this.wait(accepted,progress,signal);
    } catch (e) {
      // An explicit stop is different from a network error or navigating away.
      if (signal.aborted) {
        const current=accepted ?? await this.find(key).catch(()=>undefined);
        if(current && running(current)) await this.cancel(current).catch(()=>{});
      }
      throw e;
    }
  }

  propose(input: {draft: DraftSpec} | {edit: DayChange} | {merge: {taskId:string; expectedVersion:number}}, previous?: RuntimeTask, ask?: string) {
    const clientTurnId=requestId();
    return this.once("proposals",{...input,...parent(previous),clientTurnId,windowDay:this.day,ask},clientTurnId);
  }
  async present(task: RuntimeTask, activate=false): Promise<Shown> {
    const ref=task.result.proposal;
    if(!ref) throw new TaskError("请先补全草稿。",409);
    const result=await this.request<{presentationId:string}>(route(task)+"/presented"+(activate?"?activate=true":""),ref);
    return {...ref,...result,requestId:requestId()};
  }
  async confirm(task: RuntimeTask, seen: Shown, text?: string, acknowledge?: string) {
    if (task.result.proposal?.proposalId!==seen.proposalId) throw new TaskError("请核对最新预览。",409);
    try {
      const updated=await this.request<RuntimeTask>(route(task)+"/confirm",{...seen,text,acknowledge});
      return updated.result;
    } catch (e) {
      if (!(e instanceof LedgerError) || (e.status>0 && e.status<500)) throw e;
      const receipt=await this.request<RuntimeTask["result"]>("receipts/"+seen.requestId).catch(()=>undefined);
      if(receipt?.kind==="receipt")return receipt;
      const latest=await this.read(task).catch(()=>undefined);
      if(latest?.result.kind==="receipt")return latest.result;
      throw new TaskError("未收到确认结果，请重连核对。原操作不会重复写入。",0);
    }
  }
  park(task: RuntimeTask) {
    return this.request<RuntimeTask>(route(task)+"/park",{requestId:requestId(),expectedVersion:task.version});
  }
  cancel(task: RuntimeTask) {
    return this.request<RuntimeTask>(route(task)+"/cancel",{requestId:requestId(),expectedVersion:task.version});
  }
}
