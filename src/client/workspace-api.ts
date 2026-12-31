import type { Account, JournalApi } from "@/lib/contracts";
import type { LedgerView } from "@/lib/journal";
import { LedgerError } from "@/lib/errors";

// One instance per open workspace. Never persist a signed-in account across reloads.
export function workspaceApi(source: JournalApi): JournalApi {
  const views = new Map<
    string,
    { until: number; value: Promise<LedgerView> }
  >();
  let user: Promise<Account | null> | undefined;
  let expires = 0;
  function clear() {
    views.clear();
    user = undefined;
  }
  return {
    ...source,
    session() {
      if (!user || Date.now() >= expires) {
        expires = Date.now() + 60000;
        const previous = user;
        user = source
          .session()
          .then(async (account) => {
            if (!account || (previous && (await previous)?.id !== account.id))
              views.clear();
            return account;
          })
          .catch((e) => {
            clear();
            throw e;
          });
      }
      return user;
    },
    async login(code) {
      clear();
      const account = await source.login(code);
      return account;
    },
    async logout() {
      clear();
      await source.logout();
    },
    read(day, fresh) {
      const hit = views.get(day);
      if (!fresh && hit && hit.until > Date.now()) return hit.value;
      // Retry a dropped GET once, and only while this workspace still owns it.
      // A logout, write or newer read revokes the pending retry.
      const value: Promise<LedgerView> = source.read(day).catch(async (e) => {
        if (!(e instanceof LedgerError) || ![0, 500, 502, 503, 504].includes(e.status)) throw e;
        await new Promise(resolve => setTimeout(resolve, 250));
        if (views.get(day)?.value !== value) throw e;
        return source.read(day);
      }).catch((e) => {
        if (views.get(day)?.value === value) views.delete(day);
        throw e;
      });
      if (views.size >= 7) views.delete(views.keys().next().value!);
      views.set(day, { until: Date.now() + 60000, value });
      return value;
    },
    invalidate(days) {
      for (const day of days) views.delete(day);
      user=undefined;
      source.invalidate?.(days);
    },
    async write(day, action) {
      const result = await source.write(day, action);
      views.clear();
      views.set(day, {
        until: Date.now() + 60000,
        value: Promise.resolve(result),
      });
      return result;
    },
  };
}
