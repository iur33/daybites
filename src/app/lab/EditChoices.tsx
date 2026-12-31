import type { RuntimeTask } from "@/client/task-api";

// A label may contain arbitrary food names. Only send a fixed scope or ordinal.
export function EditChoices({ task, choose }: {
  task?: RuntimeTask;
  choose: (answer: string) => void;
}) {
  const choices = task?.status === "waiting_input" && task.result.display?.editChoices;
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
