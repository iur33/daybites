"use client";
import { PhotoCrop } from "./PhotoCrop";
import { useState, useRef, type RefObject } from "react";
import { Plus, X, ArrowUp } from "lucide-react";
import { VoiceInput } from "./VoiceInput";

import type { Photo } from "./usePhotoIntake";

type ComposerProps = {
  day: string; editor: RefObject<HTMLTextAreaElement | null>;
  onCrop:(photo:Photo,file:File)=>void;
  photos: Photo[]; onRemove:(photo:Photo)=>void; add:(files:File[])=>Promise<void>;
  voicing:boolean; setVoicing:(value:boolean)=>void; voiceEnabled:boolean; voiceHint?:string;
  text:string; setText:(value:string)=>void; submitText:()=>void;
  setError:(value:string)=>void; focused:boolean; setFocused:(value:boolean)=>void;
  closeDetails:()=>void; busy:boolean; compressing:boolean; inFlight:boolean;
  hasDraft:boolean; editing:boolean; hasRecords:boolean;
  pausePhotos: () => void; photoEnabled: boolean;
};

export function Composer({
    day, editor, photos, onCrop, onRemove, add, voicing, setVoicing, voiceEnabled, voiceHint,
    text, setText, submitText, setError, focused, setFocused, closeDetails,
    busy, compressing, inFlight, hasDraft, editing, hasRecords, pausePhotos, photoEnabled,
}:ComposerProps){
  const [cropping,setCropping]=useState<Photo>();
  const picker=useRef<HTMLInputElement>(null);
  return (
        <div className={voicing ? "composer voicing" : "composer"}>
          {!!photos.length && (
            <div className="thumbs">
              {photos.map((p, i) => (
                <span key={p.url} className="pending-image">
                  <button type="button" disabled={busy||compressing} aria-label={"裁剪照片"+(i+1)}
                    onClick={()=>{pausePhotos();setCropping(p)}}>
                    <img src={p.url} width="56" height="56" alt="待发送" />
                    <small>裁剪</small>
                  </button>
                  <button type="button" disabled={busy||compressing} aria-label="移除照片" onClick={()=>onRemove(p)}>
                    <X size={14} />
                  </button>
                </span>
              ))}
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
              compressing ? "可以先输入食物和份量…" : inFlight ? "可以继续补充，识别后一起更新" : focused
                ? hasDraft
                  ? "比如，米饭改成 120g，鸡腿去皮"
                  : editing ? "继续调整，比如改成 80g" : hasRecords ? "比如，把午餐米饭换成红薯" : "比如，120g 米饭，一个去皮鸡腿"
                : editing ? "继续修改或确认…" : hasDraft ? "继续补充…" : "这顿吃了什么？"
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
                !e.nativeEvent.isComposing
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
            aria-describedby={photoEnabled && !voicing ? "photo-notice" : undefined}
            onPointerDown={(e) => e.preventDefault()}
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
            className="send"
            onPointerDown={(e) => e.preventDefault()}
            aria-label="发送"
            disabled={voicing || compressing || (!text.trim() && (!!busy || !photos.length))}
            onClick={() => {
              submitText();
            }}
          >
            <ArrowUp size={23} />
          </button>
        </div>
  );
}
