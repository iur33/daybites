import { ChevronDown } from "lucide-react";
import type { dayProgress } from "@/lib/day-progress";
import { nutritionText } from "@/lib/presentation";

type Progress = ReturnType<typeof dayProgress>;

export function DraftSummary({ progress, date, count, folded, toggle }: {
  progress: Progress; date: string; count: number; folded: boolean; toggle: () => void;
}) {
  const [energy] = progress;
  const verb = folded ? "展开" : "收起";
  return <button type="button" className="draft-toggle" aria-label={verb + "草稿"}
      aria-controls="draft-body" aria-expanded={!folded} aria-describedby="draft-totals"
      onClick={toggle}>
    <span className="draft-badge">待确认</span>
    <span id="draft-totals">
      <span>{date} · {count} 项</span>
      <b>{energy.amount != null
        ? (energy.missing ? "已知 " : "约 ") + Math.round(energy.amount) + " kcal"
        : "热量未知"}</b>
    </span>
    <span className="draft-verb">{verb}<ChevronDown size={15} /></span>
  </button>;
}

export function DraftNutrients({ progress }: { progress: Progress }) {
  const partial = progress.some(row => row.missing && row.amount != null);
  return <div className="draft-nutrients">
    {progress.slice(1).map(({ key, label, amount, unit, missing }) =>
      <span key={key} data-nutrient={key}>
        {label}
        <b>{amount == null ? "—" : nutritionText(key, amount) + unit + (missing ? "*" : "")}</b>
      </span>)}
    {partial && <small>* 仅合计已知值</small>}
  </div>;
}
