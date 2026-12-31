"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  TaskApi, TaskError, running, type Capabilities, type DraftSpec, type RuntimeTask,
  type Shown, type TaskDisplay,
} from "@/client/task-api";
import { routeEvent } from "@/client/turn-routing";
import type { DayChange } from "@/lib/day-chat";
import { DuplicateWarning } from "@/lib/meal-duplicates";

type Props = {
  day: string; active: boolean; busy: boolean; draft?: DraftSpec;
  editing: () => boolean;
  restore: (display?: TaskDisplay)=>void;
  error: (message:string)=>void;
  progress: (message:string)=>void;
  saved: (display:TaskDisplay)=>void;
};

function stable(value: unknown): string {
  return JSON.stringify(value, (_, v) =>
    v && typeof v === "object" && !Array.isArray(v)
      ? Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])) : v);
}
function signature(value?: DraftSpec | TaskDisplay) {
  const draft=value && "heldDraft" in value && value.heldDraft ? value.heldDraft : value;
  if (!draft?.foods?.length) return "";
  return stable({day:draft.day,meal:draft.meal,foods:draft.foods,choices:draft.choices??[]});
}
function actionable(t:RuntimeTask) {
  return ["waiting_input","awaiting_confirmation","interrupted","conflict"].includes(t.status);
}

// Keep in-flight effects scoped to a single login and calendar window. A failed
// V2 operation must not be converted into a legacy mutation.
export function useTaskActions(props:Props) {
  const {day,active,busy,draft}=props;
  const latest=useRef(props);
  useEffect(()=>{latest.current=props});
  const channel=useRef<TaskApi|undefined>(undefined);
  const [enabled,setEnabled]=useState(false);
  const [features,setFeatures]=useState<string[]>([]);
  const [selected,select]=useState<RuntimeTask>();
  const [others,stash]=useState<RuntimeTask[]>([]);
  const [previousPending,setPreviousPending]=useState(false);
  const current=useRef<RuntimeTask|undefined>(undefined);
  const [syncing,setSyncing]=useState(false);
  const [shown,publish]=useState<Shown>();
  const seen=useRef<Shown|undefined>(undefined);
  const synced=useRef("");
  const revision=useRef(0);
  const activateNext=useRef(false);
  const chain=useRef<Promise<unknown>>(Promise.resolve());
  const [persisted,setPersisted]=useState("");
  const visibleKey = useMemo(() => signature(draft), [draft]);
  const [failure,failed]=useState<{key:string;conflict:boolean;message:string}>();
  const [attempt,retry]=useState(0);
  function syncError(e:unknown,key:string) {
    failed({key,conflict:e instanceof TaskError && e.status===409,
      message:e instanceof Error ? e.message : "草稿未同步。"});
  }

  function bind(task?:RuntimeTask,key="",restore=false) {
    revision.current++;
    failed(undefined);
    current.current=task;
    select(task);
    synced.current=key;
    setPersisted(key);
    seen.current=undefined;
    publish(undefined);
    if(restore) latest.current.restore(task?.result.display);
  }
  function protect(api:TaskApi) {
    if(api!==channel.current || api.day!==latest.current.day)
      throw new TaskError("会话已切换，已忽略上一页的结果。",409);
    return api;
  }
  function client(){
    if(!channel.current)throw new TaskError("请先重新连接任务。",409);
    return protect(channel.current);
  }

  useEffect(()=>{
    bind();
    stash([]);
    setPreviousPending(false);
    activateNext.current=false;
    return ()=>{
      channel.current=undefined;
      revision.current++;
      chain.current=Promise.resolve();
    };
  },[day]);

  async function connect(caps?:Capabilities) {
    if(!caps || caps.protocol!==2) {
      setEnabled(false);
      setFeatures([]);
      if(channel.current && current.current) {
        seen.current=undefined;publish(undefined);channel.current=undefined;
        latest.current.error("当前服务正在切换，已暂停提交这份预览。");
      }
      return;
    }
    const api=channel.current?.scope===caps.scope && channel.current.day===day
      ? channel.current : new TaskApi(day,caps.scope);
    if(channel.current!==api){
      if(channel.current && channel.current.scope!==caps.scope){
        // Do not reuse drafts, uploads or local history across account switches.
        window.location.reload();return;
      }
      channel.current=api;
      bind();
      stash([]);
    }
    setFeatures(caps.features??[]);
    setEnabled(caps.commit && ["meal","edit","save"].every(k=>caps.kinds.includes(k)));
    const start=revision.current, before=signature(latest.current.draft);
    // A foreground refresh may race with the debounce, a pending POST or an open editor.
    // A server conflict is resolved explicitly, without erasing unsent local edits.
    const changed=()=>api!==channel.current || start!==revision.current ||
      latest.current.editing() || before!==signature(latest.current.draft) || (!!before&&before!==synced.current);
    const list=await api.active();
    if(changed() || latest.current.busy)return;
    setPreviousPending(!!list.previousPending);
    const focus=list.tasks.find(t=>t.taskId===list.focus);
    const waiting=list.tasks.filter(t=>t!==focus && actionable(t));
    stash(waiting);
    if(!focus){
      if(current.current)bind(undefined,"",true);
      return;
    }
    if(running(focus)){
      latest.current.progress("正在恢复上次识别");
      try{
        const finished=await api.wait(focus,stage=>{if(api===channel.current)latest.current.progress(stage)});
        if(!changed()){
          if(finished.result.display?.preserveTask)await reload();
          else bind(actionable(finished)?finished:undefined,signature(finished.result.display),true);
          if(finished.result.display)latest.current.saved(finished.result.display);
        }
      }catch(e){
        if(api===channel.current)latest.current.error((e as Error).message);
      }finally{if(api===channel.current) latest.current.progress("")}
      return;
    }
    if(focus.taskId!==current.current?.taskId || focus.version!==current.current.version){
      bind(focus,signature(focus.result.display),true);
      if(focus.error)latest.current.error(focus.error);
    }
  }

  function queue<T>(fn:()=>Promise<T>):Promise<T>{
    const api=client();
    const promise=chain.current.then(()=>{protect(api);return fn()});
    chain.current=promise.catch(()=>{});
    return promise;
  }

  function sync(spec:DraftSpec, ask?:string, fresh=false) {
    const key=signature(spec);
    return queue(async()=>{
      const api=client();
      if(!fresh && ask==null && key===synced.current && current.current)return current.current;
      const previous=current.current;
      const updated=await api.propose({draft:spec},fresh?undefined:previous,ask);
      protect(api);
      if(fresh&&previous)stash(all=>[previous,...all.filter(t=>t.taskId!==previous.taskId)]);
      bind(updated,key);
      return updated;
    });
  }
  useEffect(()=>{
    if(!active||busy||!draft||!channel.current||(!enabled&&!current.current)
       ||!visibleKey||visibleKey===synced.current||current.current?.result.display?.operation==="edit")return;
    let stale=false;
    const timer=setTimeout(()=>{
      setSyncing(true);
      void sync(draft).catch(e=>{
        if(!stale)syncError(e,visibleKey);
      }).finally(()=>{if(!stale)setSyncing(false)});
    },140);
    return ()=>{stale=true;clearTimeout(timer);setSyncing(false)};
  },[active,busy,day,visibleKey,enabled,persisted,attempt]);

  // Only acknowledge a revision after React rendered its exact contents.
  const ref=selected?.result.proposal;
  const visible=selected?.result.display?.operation==="edit" || (!!visibleKey&&persisted===visibleKey);
  useEffect(()=>{
    if(!active||busy||!visible||!ref||!selected||!channel.current || seen.current?.proposalId===ref.proposalId)return;
    const api=channel.current;
    const activate=activateNext.current;
    let stale=false;
    const frame=requestAnimationFrame(()=>{
      void api.present(selected,activate).then(result=>{
        if(stale||api!==channel.current||current.current?.version!==selected.version)return;
        failed(undefined);activateNext.current=false;seen.current=result;publish(result);
        if(selected.result.display?.routingVersion)routeEvent("presented");
      }).catch(e=>{
        if(stale)return;
        if(visibleKey)syncError(e,visibleKey);
        else latest.current.error((e as Error).message);
      });
    });
    return ()=>{stale=true;cancelAnimationFrame(frame)};
  },[active,busy,visible,ref,selected,day,attempt,visibleKey]);

  async function recover(action:"retry"|"server"|"copy") {
    if(!draft || !failure || failure.key!==visibleKey || busy || syncing)return;
    failed(undefined);
    if(action==="retry"){retry(n=>n+1);return;}
    latest.current.progress("正在同步草稿");
    try {
      if(action==="copy")await sync(draft,undefined,true);
      await reload();
    } catch(e) { syncError(e,visibleKey); }
    finally { latest.current.progress(""); }
  }

  async function run(form:FormData, fresh:boolean, signal:AbortSignal, progress:(s:string)=>void) {
    const api=client();
    // A new photo can arrive during the manual-edit debounce. Save that
    // revision before parking it, without attaching it to the new request.
    if(draft)await sync(draft);
    await chain.current;
    const previous=current.current;
    let t:RuntimeTask;
    try {
      if(features.includes("routing")||previous?.result.display?.routingVersion)
        routeEvent(previous?(fresh?"switch":"continue"):"fresh");
      t=await api.recognize(form,fresh?undefined:previous,signal,progress);
    } catch (error) {
      // A continuation invalidates the prior proposal as soon as the server accepts it.
      // Never let an old confirmation button stay active after a failed continuation.
      if(api===channel.current && previous && fresh && previous.result.proposal) {
        // Starting another upload may invalidate the old presentation even
        // when the new task is later cancelled. Recheck before confirming.
        const list = await api.active().catch(() => undefined);
        if (api===channel.current && current.current===previous) {
          const focus = list?.tasks.find(t => t.taskId===list.focus);
          const saved = list?.tasks.find(t => t.taskId===previous.taskId);
          activateNext.current = !focus && saved?.version===previous.version;
          bind({...previous},synced.current);
          if (list) stash(list.tasks.filter(t=>t!==saved && actionable(t)));
        }
      } else if(api===channel.current && previous && !fresh){
        seen.current=undefined;publish(undefined);
        await reload().catch(()=>{});
      }
      throw error;
    }
    protect(api);
    if(!t.result.display)throw new TaskError("没有可显示的结果。",409);
    // A read-only interjection has its own result. The original task didn't
    // advance, but its previous acknowledgement is no longer valid.
    if(t.result.display.preserveTask && previous && !fresh && previous.taskId!==t.taskId){
      bind({...previous},synced.current);
      return t.result.display;
    }
    if(previous && t.taskId!==previous.taskId)stash(all=>[previous,...all.filter(o=>o.taskId!==previous.taskId)]);
    bind(actionable(t)?t:undefined,signature(t.result.display),!!t.result.display.heldDraft);
    return t.result.display;
  }

  async function edit(change:DayChange,ask:string) {
    const api=client();
    await chain.current;
    const previous=current.current;
    const keep=previous?.result.display?.operation==="edit";
    const t=await api.propose({edit:change},keep?previous:undefined,ask);
    protect(api);
    if(previous&&!keep)stash(all=>[previous,...all.filter(o=>o.taskId!==previous.taskId)]);
    bind(t,"",true);
    if(t.result.display)latest.current.saved(t.result.display);
  }

  async function merge(other: RuntimeTask) {
    if (!draft || busy) return;
    latest.current.progress("正在合并草稿");
    try {
      const photo = await sync(draft);
      const api = client();
      const joined = await api.propose({
        merge: { taskId: other.taskId, expectedVersion: other.version },
      }, photo);
      protect(api);
      stash(list => list.filter(t => t.taskId !== other.taskId));
      bind(joined, signature(joined.result.display), true);
    } catch (err) {
      latest.current.error((err as Error).message);
    } finally {
      latest.current.progress("");
    }
  }

  async function confirm(text?:string,acknowledge?:string){
    await chain.current;
    const api=client(),t=current.current,proof=seen.current;
    if(!t||!proof||proof.proposalId!==t.result.proposal?.proposalId||
        (t.result.display?.operation==="save"&&visibleKey!==synced.current)){
      throw new TaskError("请先核对最新预览。",409,"not_ready");
    }
    const duplicates=t.result.display?.duplicates;
    if(duplicates?.length && acknowledge!==proof.proposalId)
      throw new DuplicateWarning(duplicates,proof.proposalId);
    const result=await api.confirm(t,proof,acknowledge?undefined:text,acknowledge||undefined);
    protect(api);
    if(result.kind!=="receipt"||!result.display)throw new TaskError("请重新连接以核对确认结果。",409);
    bind();
    latest.current.saved(result.display);
    return result.display;
  }

  function park() {
    return queue(async()=>{
      const task=current.current;
      if(!task || !actionable(task))return;
      const api=client();
      const parked=await api.park(task);
      protect(api);
      if(current.current!==task)return;
      stash(all=>[parked,...all.filter(o=>o.taskId!==parked.taskId)]);
      bind(undefined,"",true);
    });
  }

  function discard() {
    return queue(async()=>{
      const t=current.current;
      if(!t)return;
      const api=client();
      await api.cancel(t);protect(api);
      if(t===current.current)bind();
    });
  }

  async function reload(){
    const api=client();
    const list=await api.active();
    protect(api);
    setPreviousPending(!!list.previousPending);
    const focus=list.tasks.find(t=>t.taskId===list.focus);
    stash(list.tasks.filter(t=>t!==focus&&actionable(t)));
    bind(focus,signature(focus?.result.display),true);
  }

  function resume(t:RuntimeTask) {
    if(current.current && !actionable(current.current))return;
    const old=current.current;
    stash(all=>[...(old?[old]:[]),...all.filter(other=>other.taskId!==t.taskId)]);
    activateNext.current=true;
    bind(t,signature(t.result.display),true);
  }
  return { connect, reload, enabled, features, selected, others, run, sync, edit, confirm, discard, resume, park, merge,
    failure:failure?.key===visibleKey?failure:undefined, recover,
    managing: enabled || !!selected, ready: !!shown && visible && shown.proposalId===ref?.proposalId,
    previousPending, draftSynced: !!selected && !!visibleKey && persisted === visibleKey,
    syncing, activeEdit:selected?.result.display?.operation==="edit"?selected.result.display:undefined,
  };
}
