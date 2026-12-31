import { useState, useSyncExternalStore } from "react";

// Scope the unsent message to this chat. Only the textarea needs each keystroke.
// The rest of the page cares whether shortcuts must be hidden, or a pending
// photo review is still for the same message.
function createMessage() {
  let value = "";
  const listeners = new Set<() => void>();
  return {
    read: () => value,
    hasText: () => !!value,
    set(next: string | ((previous: string) => string)) {
      const updated = typeof next === "string" ? next : next(value);
      if (value === updated) return;
      value = updated;
      listeners.forEach(notify => notify());
    },
    subscribe(notify: () => void) {
      listeners.add(notify);
      return () => { listeners.delete(notify); };
    },
  };
}

export type Message = ReturnType<typeof createMessage>;

export function useMessage() {
  const [message] = useState(createMessage);
  const hasText = useSyncExternalStore(message.subscribe, message.hasText, message.hasText);
  return { message, hasText, setText: message.set };
}
