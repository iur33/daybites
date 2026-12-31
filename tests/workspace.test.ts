import { test } from "node:test";
import assert from "node:assert/strict";
import { workspaceApi } from "../src/client/workspace-api";
import type { JournalApi } from "../src/lib/contracts";
import { LedgerError } from "../src/lib/errors";

test("只重试一次未完成的账本读取，退出后不重放，权限错误不重试", async () => {
  for (const [status, logout, expected] of [[0,false,2],[502,false,2],[503,true,1],[401,false,1]] as const) {
    let requests = 0;
    const api = workspaceApi({
      async read() { requests++; throw new LedgerError("failed", status); },
      async logout() {},
    } as unknown as JournalApi);
    const read = api.read("2026-08-01");
    if (logout) await api.logout();
    await assert.rejects(read, LedgerError);
    assert.equal(requests, expected);
  }
});

test("切换标签复用请求，写入后读取新结果，退出后清除", async () => {
  let reads = 0,
    sessions = 0;
  const source = {
    async session() {
      sessions++;
      return { id: "1", name: "A", local: false };
    },
    async read(day: string) {
      reads++;
      return { day };
    },
    async write(day: string) {
      return { day, undoToken: "saved" };
    },
    async logout() {},
  } as unknown as JournalApi;
  const api = workspaceApi(source);
  const day = "2026-12-16";
  await Promise.all([
    api.session(),
    api.session(),
    api.read(day),
    api.read(day),
  ]);
  assert.equal(sessions, 1);
  assert.equal(reads, 1);
  await api.write(day, { kind: "undo", token: "test", requestId: "test" });
  assert.equal((await api.read(day)).undoToken, "saved");
  assert.equal(reads, 1);
  await api.logout();
  await api.read(day);
  assert.equal(reads, 2);
});
