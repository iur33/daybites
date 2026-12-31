import type { RuntimeTask } from "@/client/task-api";
import { meals } from "@/lib/journal";

// Never send arbitrary labels as instructions. Only ordinals, scopes and
// the application's four canonical meal names may complete a question.
export function EditChoices({ task, choose }: {
  task?: RuntimeTask;
  choose: (answer: string) => void;
}) {
  if (task?.status !== "waiting_input") return null;
  const { editChoices: choices, mealFrom } = task.result.display ?? {};
  if (mealFrom) {
    return <div className="quick-actions edit-choices" role="group" aria-label="选择目标餐次">
      {meals.filter(({ id }) => id !== mealFrom).map(({ id, label }) =>
        <button key={id} type="button" onClick={() => choose("移到" + label)}>{label}</button>
      )}
    </div>;
  }
  if (!choices) return null;
  const options = choices === "scope"
    ? [{ label: "当前草稿", answer: "改草稿" }, { label: "已入账记录", answer: "已入账的那份" }]
    : choices.map((label, i) => ({ label: (i + 1) + ". " + label, answer: "第" + (i + 1) + "份" }));
  return <div className="quick-actions edit-choices" role="group" aria-label="选择修改对象">
    {options.map(({ label, answer }) =>
      <button key={answer} type="button" onClick={() => choose(answer)}>{label}</button>
    )}
  </div>;
}
