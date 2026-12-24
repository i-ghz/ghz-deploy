// What runs in the thread of ./runner.mjs: one report at a time, on a connection that can only read.
import { parentPort, resourceLimits, workerData } from 'node:worker_threads';
import { openToRead } from '../db.mjs';
import { answer } from './index.mjs';

const db = openToRead(workerData.file, resourceLimits.maxOldGenerationSizeMb * 1024 ** 2 * 0.6);
parentPort.on('message', (job) => {
  const start = performance.now();
  try {
    // One transaction: the figures of a report all come from the same moment, whatever arrives meanwhile.
    const text = db.tx(() => answer(db, job));
    parentPort.postMessage({ text, ms: performance.now() - start });
  } catch (e) {
    parentPort.postMessage({ error: e.stack || String(e) });
  }
});
