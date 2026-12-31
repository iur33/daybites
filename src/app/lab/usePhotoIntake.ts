import { useEffect, useRef, useState } from "react";
import { compressImage } from "@/client/photos";

export type Photo = { file: File; url: string };
type Options = {
  ready: boolean;
  enabled: boolean;
  error: (message: string) => void;
  selected: () => void;
};

// Local files only. A selection, crop, tab switch or clock change cannot start a request.
export function usePhotoIntake({ ready, enabled, error, selected }: Options) {
  const [photos, setPhotos] = useState<Photo[]>([]);
  const [compressing, setCompressing] = useState(false);
  const generation = useRef(0);
  const reading = useRef(false);
  const urls = useRef(new Set<string>());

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
    reading.current = false;
    urls.current.forEach(release);
    setPhotos([]);
    setCompressing(false);
  }
  useEffect(() => {
    const owned = urls.current;
    clear();
    return () => {
      generation.current++;
      owned.forEach(release);
    };
  }, [enabled]);

  async function add(files: File[]) {
    if (!files.length || reading.current || !ready) return;
    if (!enabled) { error("本站尚未启用图片识别，可以查热量或手动记餐。"); return; }
    if (files.length + photos.length > 3) { error("一次最多选 3 张照片。"); return; }
    const token = generation.current;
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
      setPhotos([...photos, ...batch.map(preview)]);
    } catch (e) {
      if (token === generation.current) error((e as Error).message);
    } finally {
      if (token === generation.current) {
        reading.current = false;
        setCompressing(false);
      }
    }
  }
  function replace(photo: Photo, file?: File) {
    if (!photos.includes(photo) || reading.current) return;
    const next = file ? preview(file) : undefined;
    release(photo.url);
    setPhotos(photos.flatMap(p => p !== photo ? [p] : next ? [next] : []));
  }
  return { photos, compressing, add, clear, replace };
}
