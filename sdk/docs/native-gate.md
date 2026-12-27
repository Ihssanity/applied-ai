# When native code ships

Recorded 2026-12-28, before any native code exists. It follows [plan.md §7](../../plan.md) and is
not changed after native results are seen. These are performance thresholds for shipping an
extension. They are not release or quality gates: those live in your `gates.toml`.

A native component ships only if **all** of these hold, on each supported Python version:

1. **Component:** its median is at least 2x faster than the Python code it replaces, on
   representative inputs, at every benchmarked size.
2. **End to end:** the median of a representative CPU-heavy task is at least 10% lower, including
   the calls into native code and the conversion of data both ways. The task is
   `end_to_end_process` on the largest workload in [the benchmarks](../benchmarks/README.md):
   one `kernvix eval run` with a baseline, gates and written reports, in a fresh process.
3. **Same behavior:** equal outputs, errors and semantics, shown by tests over the same fixtures
   and edge cases: Unicode and Arabic text, malformed input, empty and missing values, limits.
   Saved report bytes and checksums do not change.
4. **Safe to install:** a tested Python fallback, no new requirement for the base install, and no
   packaging blocker on the supported Windows and Linux versions.
5. **Reproducible:** warm runs, repeated, with median and spread, and the machine, versions and
   workload recorded. One timing or a microbenchmark alone does not count.

The comparison is with the Python code as it is at the time. If a Python-only change to the same
code is available and cheap, measure the prototype against that too and say so.

If no hot spot can meet these, or the prototype misses any of them, keep the benchmark record,
call the prototype educational or deferred, and ship the Python path. The Python SDK does not
need Rust to be released.
