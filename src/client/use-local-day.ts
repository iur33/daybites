import { useEffect, useState } from "react";
import { localDay } from "@/lib/meal-date";

export function useLocalDay() {
  const [today, setToday] = useState(() => localDay());
  useEffect(() => {
    let midnight: number;
    const refresh = () => {
      const now = new Date();
      setToday(localDay(now));
      window.clearTimeout(midnight);
      const next = new Date(now);
      next.setHours(24, 0, 0, 0);
      midnight = window.setTimeout(refresh, next.getTime() - now.getTime());
    };
    refresh();
    // Also recover from sleep, timezone changes or a corrected system clock.
    const timer = setInterval(refresh, 60000);
    document.addEventListener("visibilitychange", refresh);
    window.addEventListener("focus", refresh);
    return () => {
      clearInterval(timer);
      window.clearTimeout(midnight);
      document.removeEventListener("visibilitychange", refresh);
      window.removeEventListener("focus", refresh);
    };
  }, []);
  return today;
}
