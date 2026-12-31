import { useState } from "react";
import { CheckCircle2, ScanLine } from "lucide-react";
import type { JournalApi, Photos } from "@/lib/contracts";
import type { ProductDraft } from "@/lib/journal";
import { providerLabel, type ModelProvider } from "@/lib/site-model";
import { LedgerError } from "@/lib/errors";
import { PhotoPicker } from "../record/PhotoPicker";

export type ImportOptions = {
  provider?: ModelProvider;
  scanLabel?: JournalApi["scanLabel"];
  run: (operation: () => Promise<void>) => void;
  resetError: () => void;
};

export function LabelImport({ scanLabel, run, resetError, fill, provider }: ImportOptions & {
  fill: (draft: ProductDraft) => void;
}) {
  const [photos, setPhotos] = useState<Photos>([]);
  const [note, setNote] = useState("");
  const [status, setStatus] = useState<"ready" | "reading" | "filled">("ready");
  const [error, setError] = useState("");
  if (!scanLabel) return <p className="muted">未开启营养表识别，可按包装上的营养表手动填写。</p>;

  function reset() { setStatus("ready"); setError(""); resetError(); }
  const read = () => run(async () => {
    setError("");
    setStatus("reading");
    try {
      fill(await scanLabel(note.trim(), photos));
      setStatus("filled");
    } catch (err) {
      setStatus("ready");
      if (err instanceof LedgerError && err.status === 401) throw err;
      setError(err instanceof Error ? err.message : "识别失败，请重试或手动填写。");
    }
  });
  return <section className="label-import" aria-label="营养表识别">
    <PhotoPicker purpose="label" photos={photos} enabled run={run} change={next => { reset(); setPhotos(next); }} />
    {!photos.length ? <p className="hint">识别后可修改，确认保存才会更新食品库，不计入餐次。</p>
      : status === "filled" ? <div className="spread">
        <span role="status"><CheckCircle2 size={16} />已填入，请核对后保存</span>
        <button type="button" className="link" onClick={reset}>重新识别</button>
      </div> : <>
        <input aria-label="营养表补充说明" placeholder="选填，如一袋 120 克，共 6 块" maxLength={500}
          value={note} onChange={e => setNote(e.target.value)} />
        <p className="hint">仅识别同一款食品。照片和补充说明将交给 {providerLabel(provider)} 识别，照片不会存入食品库。</p>
        <button type="button" className="primary compact" onClick={read} disabled={status === "reading"}>
          <ScanLine size={18} />{status === "reading" ? "正在识别…" : "识别并填入"}
        </button>
        {error && <p role="alert" className="error">{error}</p>}
      </>}
  </section>;
}
