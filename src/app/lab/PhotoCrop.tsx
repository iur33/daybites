import { useEffect, useRef, useState } from "react";
import type { Photo } from "./usePhotoIntake";
import { compressImage } from "@/client/photos";
import styles from "./PhotoCrop.module.css";

const edges = ["左","右","上","下"];
export function PhotoCrop({photo,close,apply}:{
  photo:Photo; close:()=>void; apply:(file:File)=>void;
}) {
  const dialog=useRef<HTMLDialogElement>(null);
  const image=useRef<HTMLImageElement>(null);
  const [cuts,setCuts]=useState([0,0,0,0]);
  const [left,right,top,bottom]=cuts;
  const [saving,setSaving]=useState(false);
  const [error,setError]=useState("");
  useEffect(()=>{
    const el=dialog.current!;
    el.showModal();
    return ()=>el.close();
  },[]);
  async function save(){
    setSaving(true);
    try {
      const img=image.current!;
      const w=img.naturalWidth,h=img.naturalHeight;
      const x=Math.ceil(w*left/100),y=Math.ceil(h*top/100);
      const canvas=document.createElement("canvas");
      canvas.width=Math.max(0,Math.floor(w*(100-right)/100)-x);
      canvas.height=Math.max(0,Math.floor(h*(100-bottom)/100)-y);
      if(!canvas.width || !canvas.height) throw Error();
      const ctx=canvas.getContext("2d")!;
      ctx.drawImage(img,x,y,canvas.width,canvas.height,0,0,canvas.width,canvas.height);
      const blob=await new Promise<Blob|null>(resolve=>canvas.toBlob(resolve,"image/png"));
      if(!blob) throw Error();
      const file=await compressImage(new File([blob],"crop.png",{type:"image/png"}));
      if(dialog.current?.open) apply(file);
    } catch {
      setError("裁剪失败，请调整范围后重试。");
      setSaving(false);
    }
  }
  return <dialog ref={dialog} className={styles.crop} aria-label="裁剪照片"
    onCancel={e=>{e.preventDefault();if(!saving)close();}}>
    <strong>裁剪照片</strong>
    <p>拖动滑块裁掉四边。发送时只上传亮区。</p>
    <div className={styles.frame}>
      <img ref={image} src={photo.url} alt="裁剪预览" />
      <div style={{inset:top+"% "+right+"% "+bottom+"% "+left+"%"}} />
    </div>
    {edges.map((edge,i)=><label key={edge}>{edge}
      <input type="range" aria-label={"裁掉"+edge+"边"} disabled={saving} min="0" max={95-cuts[i^1]} value={cuts[i]}
        onChange={e=>setCuts(cuts.map((v,j)=>i===j?Number(e.target.value):v))}/>
      {cuts[i]}%
    </label>)}
    {error && <p role="alert">{error}</p>}
    <footer>
      <button type="button" disabled={saving} onClick={close}>取消</button>
      <button type="button" disabled={saving||!cuts.some(Boolean)} onClick={save}>应用裁剪</button>
    </footer>
  </dialog>;
}
