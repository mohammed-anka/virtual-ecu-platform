/*
 * Shared helpers for on-target native test applications.
 *
 * Portable C11 + POSIX threads only. OS-specific bits are guarded:
 *   __linux__  - sched_setaffinity / sysconf online CPUs
 *   __QNX__    - ThreadCtl / sysconf online CPUs (QNX SDP)
 * Keep application logic free of OS headers; add shims here instead.
 */
#ifndef NATIVE_APP_COMMON_H
#define NATIVE_APP_COMMON_H

#include <stddef.h>

/* Monotonic clock in seconds (CLOCK_MONOTONIC on Linux and QNX). */
double na_now_sec(void);

/* Sleep for the given milliseconds (nanosleep; interrupted by signals). */
void na_sleep_ms(long ms);

/* Number of online CPUs, at least 1. */
long na_online_cpus(void);

/*
 * Best-effort pin of the calling thread to CPU `cpu_index`
 * (modulo online CPUs). Returns 0 on success, -1 if unsupported.
 * Never fatal: load generation works without affinity.
 */
int na_pin_thread_to_cpu(long cpu_index);

/* Parse a long argument value; returns 0 on success. */
int na_parse_long(const char *text, long *out);

/*
 * Emit a single-line JSON result object to stdout (and flush).
 * The ECU Native App Manager captures the last JSON line on stdout
 * as the app result, so print exactly one result line at exit.
 */
void na_emit_result_json(const char *json_line);

#endif /* NATIVE_APP_COMMON_H */
