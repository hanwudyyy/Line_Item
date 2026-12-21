import assert from 'node:assert/strict';
import test from 'node:test';
import { ProjectHistory, type ProjectPage, type ProjectQuery } from '../src/lib/projectHistory.ts';

type Call = ProjectQuery & { ok: (count?: number, total?: number, from?: number) => Promise<void>; fail: () => Promise<void> };
const flush = () => new Promise<void>((r) => { setImmediate(r); });
const wait = (ms: number) => new Promise<void>((r) => { setTimeout(r, ms); });

/** 请求由测试决定何时返回；故意不理会 signal，模拟取消不了的旧响应。 */
function setup(total = 205) {
  const calls: Call[] = [];
  const h = new ProjectHistory((q) => new Promise<ProjectPage>((resolve, reject) => {
    calls.push({
      ...q,
      ok: (count = Math.min(q.limit, total - q.offset), all = total, from = q.offset) => {
        resolve({ items: Array.from({ length: count }, (_, i) => ({ project_id: `${q.query}${q.archived ? '#' : ''}${from + i}` })) as ProjectPage['items'],
          total: all, all_total: total, archived_total: 0 });
        return flush();
      },
      fail: () => { reject(new Error('500')); return flush(); },
    });
  }), 100, 20);
  return { h, calls, ids: () => h.getState().projects.map((p) => p.project_id) };
}

test('100 → 200 → 205：第二页先失败再重试，连点只发一次', async () => {
  const { h, calls, ids } = setup();
  h.start(); void h.loadMore();
  assert.equal(calls.length, 1); // 首屏没回来不能翻页
  await calls[0].ok();
  void h.loadMore(); void h.loadMore();
  assert.deepEqual(calls.map((c) => c.offset), [0, 100]);
  await calls[1].fail();
  assert.equal(h.getState().more, 'error');
  assert.equal(h.getState().failed, false);
  assert.equal(ids().length, 100);
  void h.loadMore(); void h.loadMore();
  assert.equal(calls.length, 3);
  assert.equal(calls[2].offset, 100); // 失败不推进
  await calls[2].ok();
  void h.loadMore(); await calls[3].ok();
  assert.equal(calls[3].offset, 200);
  assert.equal(new Set(ids()).size, 205);
  assert.equal(h.getState().hasMore, false);
  await h.loadMore();
  assert.equal(calls.length, 4);
});

test('防抖期间、搜索完成后、切换归档后返回的旧分页都不落地', async () => {
  for (const settle of ['ok', 'fail'] as const) {
    const { h, calls, ids } = setup();
    h.start(); await calls[0].ok(); void h.loadMore();
    h.setQuery('B'); void h.loadMore();
    assert.equal(calls.length, 2);
    assert.equal(calls[1].signal.aborted, true);
    await calls[1][settle]();
    assert.equal(ids().length, 100);
    assert.deepEqual([h.getState().stale, h.getState().more, h.getState().total], [true, 'idle', 205]);
    await wait(30); await calls[2].ok(100, 150);
    void h.loadMore();
    const old = calls[3];
    h.setArchived(true); await wait(5); await calls[4].ok(3, 3);
    await old[settle]();
    assert.deepEqual(ids(), ['B#0', 'B#1', 'B#2']);
    assert.deepEqual([h.getState().total, h.getState().more], [3, 'idle']);
  }
});

test('A → B → A：查询词相同但版本不同，旧响应仍作废，也不释放新锁', async () => {
  const { h, calls, ids } = setup();
  h.start(); await calls[0].ok(); h.setQuery('A'); await wait(30); await calls[1].ok(100, 150);
  void h.loadMore(); const old = calls[2];
  h.setQuery('B'); h.setQuery('A'); await wait(30);
  await calls[3].ok(100, 150);
  void h.loadMore();
  await old.ok(50, 999);
  assert.equal(ids().length, 100);
  assert.equal(h.getState().total, 150);
  void h.loadMore();
  assert.equal(calls.length, 5); // 新的一页仍在途，锁没有被旧请求放开
  await calls[4].ok(50, 150);
  assert.equal(ids().length, 150);
});

test('重复条目去重，但下一页按服务端原始条数推进', async () => {
  const { h, calls, ids } = setup();
  h.start(); await calls[0].ok(); void h.loadMore(); await calls[1].ok(100, 205, 98);
  assert.equal(ids().length, 198);
  void h.loadMore();
  assert.equal(calls[2].offset, 200);
});

test('刷新与卸载使旧请求失效；首屏刷新失败保留已有行', async () => {
  const { h, calls, ids } = setup();
  h.start(); await calls[0].ok(); void h.loadMore(); void h.reload();
  await calls[1].ok();
  assert.equal(ids().length, 100);
  await calls[2].fail();
  assert.deepEqual([h.getState().failed, h.getState().stale, ids().length], [true, false, 100]);
  void h.reload(); h.stop(); await calls[3].ok(1, 1);
  assert.equal(ids().length, 100);
  h.setQuery('x'); await wait(30);
  assert.equal(calls.length, 4); // 停止后不再发请求
  h.start(); await calls[4].ok(2, 2);
  assert.deepEqual(ids(), ['x0', 'x1']);
});
