import { useEffect, useEffectEvent, useRef, useState } from "react";
import { compressImage } from "@/client/photos";
import { localDay } from "@/lib/meal-date";

export type Photo = { file: File; url: string };
type Options = {
  day: string;
  ready: boolean;
  enabled: boolean;
  error: (message: string) => void;
  selected: () => void;
  recognize: () => void;
};

// A batch is local until the timer fires or the user explicitly submits it.
// Typing never resets the timer and never becomes part of an automatic upload.
export function usePhotoIntake({ day, ready, enabled, error, selected, recognize }: Options) {
  const [photos, setPhotos] = useState<Photo[]>([]);
  const [compressing, setCompressing] = useState(false);
  const [paused, setPaused] = useState(false);
  const [cropFirst, setCropFirst] = useState(false);
  const generation = useRef(0);
  const reading = useRef(false);
  const queued = useRef<number | undefined>(undefined);
  const urls = useRef(new Set<string>());

  function cancelTimer() {
    window.clearTimeout(queued.current);
    queued.current = undefined;
  }
  function pause() {
    cancelTimer();
    setPaused(true);
  }
  function release(url: string) {
    if (urls.current.delete(url)) URL.revokeObjectURL(url);
  }
  function preview(file: File) {
    const url = URL.createObjectURL(file);
    urls.current.add(url);
    return { file, url };
  }
  function clear() {
    generation.current++;
    cancelTimer();
    reading.current = false;
    urls.current.forEach(release);
    setPhotos([]);
    setPaused(false);
    setCompressing(false);
  }
  useEffect(() => {
    const owned = urls.current;
    clear();
    return () => {
      generation.current++;
      cancelTimer();
      owned.forEach(release);
    };
  }, [enabled]);

  // Keep an unsent selection on this device when the calendar changes.
  // Crossing midnight never grants permission to upload it in the new day.
  const selectionDay = useRef(day);
  useEffect(() => {
    if (selectionDay.current !== day && (reading.current || urls.current.size)) pause();
    selectionDay.current = day;
  }, [day]);

  const start = useEffectEvent(() => {
    if (!ready || !enabled || paused || reading.current || !photos.length || day !== localDay()) return;
    pause(); // Stopping or losing a response must never cause a second upload.
    recognize();
  });
  useEffect(() => {
    if (!photos.length || paused || compressing) return;
    // Leaving the page or opening a different flow suspends this batch.
    // Returning later must not silently start a delayed upload.
    if (!ready || !enabled) { pause(); return; }
    // Collect rapid additional selections as one request, up to three images.
    queued.current = window.setTimeout(start, 1100);
    return cancelTimer;
  }, [day, photos, paused, compressing, ready, enabled]);

  async function add(files: File[]) {
    if (!files.length || reading.current || !ready) return;
    if (!enabled) { error("本站尚未启用图片识别，可以查热量或手动记餐。"); return; }
    if (files.length + photos.length > 3) { pause(); error("一次最多选 3 张照片。"); return; }
    const token = generation.current;
    cancelTimer();
    reading.current = true;
    selected();
    setCompressing(true);
    error("");
    try {
      const batch: File[] = [];
      for (const file of files) {
        batch.push(await compressImage(file));
        if (token !== generation.current) return;
      }
      if (!photos.length) setPaused(cropFirst || day !== localDay());
      setPhotos([...photos, ...batch.map(preview)]);
    } catch (e) {
      if (token === generation.current) { pause(); error((e as Error).message); }
    } finally {
      if (token === generation.current) {
        reading.current = false;
        setCompressing(false);
      }
    }
  }
  function replace(photo: Photo, file?: File) {
    if (!photos.includes(photo)) return;
    cancelTimer();
    release(photo.url);
    const next = file ? preview(file) : undefined;
    setPhotos(photos.flatMap(p => p !== photo ? [p] : next ? [next] : []));
    if (!file && photos.length === 1) setPaused(false);
  }
  return { photos, compressing, paused, pause, cropFirst, setCropFirst, add, clear, replace };
}
