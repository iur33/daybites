import { useEffect, useState } from "react";
import { Camera, ImagePlus, X } from "lucide-react";
import { compressImage } from "@/client/photos";
import { maxPhotos, type Photos } from "@/lib/contracts";
import { providerLabel, type ModelProvider } from "@/lib/site-model";

function Preview({ file }: { file: File }) {
  const [src, setSrc] = useState<string>();
  useEffect(() => {
    const url = URL.createObjectURL(file);
    setSrc(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);
  return <img src={src} alt="所选照片预览" />;
}

export function PhotoPicker({ photos, previous = [], change, run, enabled, purpose = "meal", provider }: {
  provider?: ModelProvider;
  photos: Photos; previous?: Photos; change: (photos: Photos) => void;
  run: (operation: () => Promise<void>) => void; enabled: boolean; purpose?: "meal" | "label";
}) {
  const label = purpose === "label";
  function select(input: HTMLInputElement) {
    const selected = Array.from(input.files ?? []);
    input.value = "";
    if (!selected.length) return;
    run(async () => {
      if (photos.length + selected.length > maxPhotos) throw new Error(`一次最多添加 ${maxPhotos} 张图片，已选照片会保留。`);
      const next = [...photos];
      // Decode sequentially to limit peak memory on mobile devices.
      for (const file of selected) next.push(await compressImage(file));
      change(next);
    });
  }
  return <div className="photo-picker">
    {photos.length > 0 && <div className="photo-previews">
      {photos.map((file, index) => <div key={index}>
        <Preview file={file} />
        <span>{previous.includes(file) ? "上次 · " : ""}图 {index + 1}</span>
        <button type="button" aria-label={"移除图片 " + (index + 1)}
          onClick={() => change(photos.filter((_, i) => i !== index))}><X size={15} /></button>
      </div>)}
    </div>}
    {photos.length < maxPhotos && <label className={photos.length ? "more-photos" : ""}>
      <span className="picker-icon">{photos.length ? <ImagePlus size={20} /> : <Camera size={24} />}</span>
      <span>{photos.length ? "继续添加" : label ? "上传营养表照片" : "拍照或从相册添加"}<small>{photos.length} / {maxPhotos}</small></span>
      {!photos.length && <span className="picker-note">{label ? "拍照或从相册选择，可一起上传包装正面" : "餐前、餐后和营养表可一起上传，顺序不限"}</span>}
      <input aria-label={label ? "上传营养表照片" : "添加照片"} type="file" accept="image/*" multiple onChange={event => select(event.target)} />
    </label>}
    {!label && <p className="hint">{enabled ? <>可只上传营养表。图文及相关食品库、餐次信息会按需发送给 {providerLabel(provider)} 分析。输入「不联网」可关闭额外的公开资料搜索。餐前照在本页暂存最多 4 小时。</> :
      "本机未配置 AI，可预览照片。记餐请用快捷示例或手动录入。"}</p>}
  </div>;
}
