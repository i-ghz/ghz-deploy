// For the tests that measure or wait, on a machine that may be busy with something else.

/** Milliseconds this process has worked since it started. The time it waited for the processor does not count. */
export const worked = () => {
  const { user, system } = process.cpuUsage();
  return (user + system) / 1000;
};

/** Waits until `done()` says yes, 10 seconds at most. The test then looks at what it got. */
export async function until(done) {
  for (let i = 0; i < 1000 && !done(); i += 1) await new Promise((r) => setTimeout(r, 10));
}
