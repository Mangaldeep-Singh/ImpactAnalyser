---
name: performance-profiling
description: Measure a reported scan, linking, or rendering bottleneck before optimizing it.
---

# Performance Profiling

Attribute cost to an analysis stage on a representative workload.

## Workflow

Record interpreter, fixture shape and invocation. Measure repeated unprofiled runs under comparable cache conditions. Use standard-library cProfile for CPU attribution or tracemalloc for Python allocations. Recheck elapsed time without instrumentation.

## Expected output

Baseline and comparison with workload size, timing spread, dominant stage and measurement limitations.

## Verification

Compare report bytes on the same input before and after a proposed optimization. Keep setup and fixture generation outside the measured interval.
