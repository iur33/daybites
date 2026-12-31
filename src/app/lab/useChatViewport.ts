import { useEffect, type RefObject } from "react";

type ElementRef<T> = RefObject<T | null>;

// Follow the keyboard's actual geometry. Interpolating the height of the whole
// page a second time forces layout of the transcript on every animation frame.
export function useChatViewport(
  active: boolean,
  container: ElementRef<HTMLDivElement>,
  editor: ElementRef<HTMLTextAreaElement>,
  list: ElementRef<HTMLDivElement>,
) {
  useEffect(() => {
    const home = container.current;
    const stream = list.current;
    if (!active || !home || !stream) return;

    const viewport = window.visualViewport;
    let settling = 0;
    let width = window.innerWidth;
    let resting = window.innerHeight;
    let lastHeight = 0;
    let lastTop = -1;
    const fit = () => {
      // The browser already reports the keyboard's motion. Scheduling another
      // frame here can leave the composer one whole frame behind on WebKit.
      if (!viewport || viewport.scale !== 1) return;
      const { innerWidth, innerHeight } = window;
      const { height, offsetTop } = viewport;
      const field = document.activeElement;
      const editing = field?.matches("textarea, input") && home.contains(field);
      // In standalone mode the layout viewport can shrink along with the keyboard.
      if (width !== innerWidth || (!settling && !editing)) {
        width = innerWidth;
        resting = innerHeight;
      }
      if (height !== lastHeight) home.style.height = height + "px";
      if (offsetTop !== lastTop) home.style.top = offsetTop + "px";
      lastHeight = height;
      lastTop = offsetTop;
      home.classList.toggle("keyboard", Math.max(resting, innerHeight) - height > 80);
    };
    const afterBlur = () => {
      clearTimeout(settling);
      settling = window.setTimeout(() => { settling = 0; fit(); }, 350);
    };
    const outside = (event: PointerEvent) => {
      if (document.activeElement !== editor.current || !(event.target instanceof Element)) return;
      // The keyboard must not move a pressed control before pointerup. A click
      // can still close the editor, open a sheet or start recording afterwards.
      if (home.contains(event.target) && event.target.closest("button, summary")) {
        event.preventDefault();
      } else if (!event.target.closest(".dock, .ticket")) {
        editor.current?.blur();
      }
    };

    // Don't move people who scrolled up to read. A resize may dispatch scroll
    // before ResizeObserver has delivered the new size.
    let lastHeightSeen = stream.clientHeight;
    let pinned = true;
    const track = () => {
      if (stream.clientHeight === lastHeightSeen)
        pinned = stream.scrollHeight - stream.scrollTop - lastHeightSeen < 12;
    };
    const follow = new ResizeObserver(() => {
      lastHeightSeen = stream.clientHeight;
      if (pinned && !stream.firstElementChild?.classList.contains("intro"))
        stream.scrollTop = stream.scrollHeight;
    });
    track();
    follow.observe(stream);
    stream.addEventListener("scroll", track, { passive: true });
    fit();
    home.addEventListener("focusout", afterBlur);
    window.addEventListener("resize", fit);
    viewport?.addEventListener("resize", fit);
    viewport?.addEventListener("scroll", fit);
    document.addEventListener("pointerdown", outside);
    return () => {
      clearTimeout(settling);
      home.removeEventListener("focusout", afterBlur);
      window.removeEventListener("resize", fit);
      viewport?.removeEventListener("resize", fit);
      viewport?.removeEventListener("scroll", fit);
      document.removeEventListener("pointerdown", outside);
      stream.removeEventListener("scroll", track);
      follow.disconnect();
      home.classList.remove("keyboard");
      home.style.removeProperty("height");
      home.style.removeProperty("top");
    };
  }, [active, container, editor, list]);
}
