// Reports run in a thread of their own: a big one takes a second or two, and the visits that arrive must not wait for it.
import { Worker } from 'node:worker_threads';
import { answer } from './index.mjs';

const IDLE = 5 * 60_000; // then the thread ends, and gives its memory back
const LIMIT = 60_000; // for one report
const MOST = 50; // reports waiting
const MEMORY = 256; // MB of the thread: a report that comes near it stops with an error (openToRead), the server goes on

/** In the same thread: for a database in memory, which no other thread can open. */
export const inline = (db) => {
  const run = async (job) => {
    const start = performance.now();
    return { text: answer(db, job), ms: performance.now() - start };
  };
  return Object.assign(run, { stop() {} });
};

/**
 * run({ site, name, query }) => { text, ms }: the report as JSON (null: no such report), and what it took. One at a time, in
 * the order they were asked. The thread starts with the first one.
 */
export function inThread(file, { idle = IDLE, limit = LIMIT, most = MOST, memory = MEMORY, script = new URL('./thread.mjs', import.meta.url) } = {}) {
  let worker = null, busy = null, rest;
  const queue = [];

  function begin() {
    const w = new Worker(script, { workerData: { file }, resourceLimits: { maxOldGenerationSizeMb: memory, maxYoungGenerationSizeMb: 16 } });
    w.unref(); // it never keeps the server from ending
    // After an error the next report gets a new thread too. What the failed one left in memory would be counted as theirs (openToRead),
    // and each of them would stop before Node has cleaned it: one report too large would close all the others.
    w.on('message', ({ error, ...result }) => w === worker && (error ? fail(new Error(error)) : end(null, result)));
    w.on('error', (e) => w === worker && fail(e));
    w.on('exit', (code) => w === worker && fail(new Error(`the thread of the reports ended (${code})`)));
    return w;
  }
  function stop() {
    clearTimeout(rest);
    worker?.terminate();
    worker = null;
  }
  function next() {
    clearTimeout(rest);
    if (busy) return;
    busy = queue.shift() ?? null;
    if (!busy) return void (rest = setTimeout(stop, idle).unref());
    worker ??= begin();
    busy.limit = setTimeout(() => fail(new Error(`the report ${busy.job.name} took more than ${limit / 1000} s`)), limit).unref();
    worker.postMessage(busy.job);
  }
  function end(error, result) {
    const done = busy;
    busy = null;
    clearTimeout(done?.limit);
    if (error) done?.reject(error);
    else done?.resolve(result);
    next();
  }
  function fail(error) {
    stop(); // the next report gets a new thread
    end(error);
  }
  const run = (job) => new Promise((resolve, reject) => {
    if (queue.length >= most) return reject(Object.assign(new Error('too many reports are waiting'), { status: 503 }));
    queue.push({ job, resolve, reject });
    next();
  });
  return Object.assign(run, { stop });
}
