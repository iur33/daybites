"use client";
import { PhotoCrop } from "./PhotoCrop";
import { useLayoutEffect, useState, useRef, useSyncExternalStore, type RefObject } from "react";
import { Plus, X, ArrowUp } from "lucide-react";
import { VoiceInput } from "./VoiceInput";

import type { Message } from "./useMessage";
import type { Photo } from "./usePhotoIntake";

type ComposerProps = {
  day: string; editor: RefObject<HTMLTextAreaElement | null>;
  onCrop:(photo:Photo,file:File)=>void;
  photos: Photo[]; onRemove:(photo:Photo)=>void; add:(files:File[])=>Promise<void>;
  voicing:boolean; setVoicing:(value:boolean)=>void; voiceEnabled:boolean; voiceHint?:string;
  message: Message; submitText:()=>void; disclosure: string;
  setError:(value:string)=>void; focused:boolean; setFocused:(value:boolean)=>void;
  closeDetails:()=>void; busy:boolean; compressing:boolean; inFlight:boolean;
  hasDraft:boolean; editing:boolean; hasRecords:boolean;
  photoEnabled: boolean;
};

export function Composer({
    day, editor, photos, onCrop, onRemove, add, voicing, setVoicing, voiceEnabled, voiceHint,
    message, submitText, disclosure, setError, focused, setFocused, closeDetails,
    busy, compressing, inFlight, hasDraft, editing, hasRecords, photoEnabled,
}:ComposerProps){
  const [cropping,setCropping]=useState<Photo>();
  const picker=useRef<HTMLInputElement>(null);
  const text = useSyncExternalStore(message.subscribe, message.read, message.read);
  const setText = message.set;
  const expanded = focused || compressing || !!photos.length || text.includes("\n") || text.length > 12 || (voicing && !!text);
  const canSend = !voicing && (!!text.trim() || (!!photos.length && !busy));
  useLayoutEffect(() => { if (voicing) editor.current?.blur(); }, [voicing, editor]);
  useLayoutEffect(() => {
    const field = editor.current;
    if (!field || CSS.supports("field-sizing", "content")) return;
    if (!expanded || (text.length < 12 && !text.includes("\n"))) {
      field.style.removeProperty("height");
      return;
    }
    field.style.height = "auto";
    field.style.height = Math.min(116, field.scrollHeight) + "px";
  }, [editor, expanded, text]);
  return (
        <div className={"composer" + (expanded ? " expanded" : "") + (voicing ? " voicing" : "")}>
          {!!photos.length && (
            <div className="thumbs">
              {photos.map((p, i) => (
                <span key={p.url} className="pending-image">
                  <button type="button" disabled={busy||compressing} aria-label={"裁剪照片"+(i+1)}
                    onClick={()=>setCropping(p)}>
                    <img src={p.url} width="56" height="56" alt="待发送" />
                    <small>裁剪</small>
                  </button>
                  <button type="button" disabled={busy||compressing} aria-label="移除照片" onClick={()=>onRemove(p)}>
                    <X size={14} />
                  </button>
                </span>
              ))}
              <small id="photo-notice" role="status">{inFlight ? "正在识别" : "待发送"}<br/>{inFlight ? "确认后入账" : "发送后识别"}</small>
            </div>
          )}
          {cropping && photos.includes(cropping) && <PhotoCrop photo={cropping}
            close={()=>setCropping(undefined)}
            apply={file=>{onCrop(cropping,file);setCropping(undefined)}}/>}
          <textarea
            ref={editor}
            readOnly={voicing}
            rows={1}
            aria-label="记餐输入框"
            aria-describedby="input-disclosure"
            onPointerDown={e => {
              const input = e.currentTarget;
              if (e.pointerType !== "touch" || document.activeElement === input ||
                  !CSS.supports("-webkit-touch-callout", "none")) return;
              // Keep iOS from auto-centering the caret by scrolling the whole page.
              input.style.opacity = "0";
              input.focus({ preventScroll: true });
              requestAnimationFrame(() => { input.style.opacity = ""; });
            }}
            onFocus={() => {
              closeDetails();
              setFocused(true);
            }}
            onBlur={() => setFocused(false)}
            maxLength={800}
            value={text}
            placeholder={
              compressing ? "正在本机准备照片…" : inFlight ? "可继续补充…" :
              photos.length ? "可补充说明，发送后识别" : hasDraft ? "说说要改哪里…" : focused
                ? editing ? "继续调整份量…" : hasRecords ? "记一餐或改记录…" : "输入食物和份量…"
                : editing ? "继续修改或确认…" : "这顿吃了什么？"
            }
            onChange={(e) => setText(e.target.value)}
            onPaste={(e) => {
              if (!busy && e.clipboardData.files.length) {
                e.preventDefault();
                void add(Array.from(e.clipboardData.files));
              }
            }}
            onKeyDown={(e) => {
              if (
                e.key === "Enter" &&
                !e.shiftKey &&
                !e.nativeEvent.isComposing && e.nativeEvent.keyCode !== 229
              ) {
                e.preventDefault();
                submitText();
              }
            }}
          />
          <button
            type="button"
            className="attach" disabled={busy || compressing || !photoEnabled || voicing}
            aria-label="添加图片"
            title="选择图片，发送后识别"
            aria-describedby={photos.length ? "photo-notice" : undefined}
            onClick={() => picker.current?.click()}
          >
            <Plus size={25} />
          </button>
          <input
            ref={picker}
            hidden
            type="file"
            multiple
            disabled={busy || compressing || !photoEnabled || voicing}
            aria-label="选择图片"
            accept="image/*"
            onChange={(e) => {
              if (e.target.files?.length) void add(Array.from(e.target.files));
              e.target.value = "";
            }}
          />
          <small id="input-disclosure" title={disclosure}>{disclosure}</small>
          <VoiceInput key={day} enabled={voiceEnabled && !busy} hint={voiceHint}
            onActive={setVoicing} onError={setError}
            onText={transcript=>{
              const existing=editor.current?.value ?? "";
              const next=existing+(/[^，。！？、,.!?\s]$/.test(existing)?"，":"")+transcript;
              if(next.length>800) {
                setError("合并后超过 800 字，请分段复制转写内容："+transcript);
                return;
              }
              setText(next);
            }}
          />
          <button
            className="send" type="button" hidden={!canSend}
            aria-label="发送"
            disabled={compressing || !canSend}
            onClick={submitText}
          >
            <ArrowUp size={23} />
          </button>
        </div>
  );
}
