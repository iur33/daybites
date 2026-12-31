import { Sheet } from "@/components/ui";
import type { Turn } from "@/lib/chat-window";
import { ChatPhotos } from "./ChatPhotos";

type Props = {
  turn: Turn;
  question: string;
  close: () => void;
  submit: (includePhoto: boolean) => void;
};

export function PhotoReviewDecision({ turn, question, close, submit }: Props) {
  return (
    <Sheet title="这次需要复查原图吗？" busy={false} error="" close={close}>
      <div className="stack photo-decision">
        <ChatPhotos turn={turn} active />
        <p>{question}</p>
        <p className="hint">
          复查会把这组 {turn.photoCount} 张照片发给模型，仅限本次。
          选择仅发送文字，或在提问中明确撤回授权，都只会使用已有的解析文字。
        </p>
        <button type="button" className="primary" onClick={() => submit(false)}>仅发送文字</button>
        <button type="button" className="secondary" onClick={() => submit(true)}>复查原图并发送</button>
      </div>
    </Sheet>
  );
}
