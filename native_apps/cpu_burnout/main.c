/*
 * cpu_burnout — on-target CPU load generator (native test payload).
 *
 * Burns CPU on N threads at a configurable duty cycle for a bounded
 * duration, then prints one JSON result line on stdout:
 *
 *   {"app":"cpu_burnout","status":"finished","duration_sec":2.0,
 *    "threads":1,"intensity_percent":50,"iterations":123456,
 *    "cpu_time_sec":1.01}
 *
 * Safety caps are enforced here AND server-side by the ECU Native
 * App Manager, regardless of who launches the binary:
 *   --duration-sec        1..60   (default 5)
 *   --threads             1..64, capped at online CPUs (default 1)
 *   --intensity-percent   1..100  (default 100)
 *
 * SIGTERM/SIGINT stop the load gracefully; status becomes "stopped".
 * Portable C11 + pthreads; OS specifics live in ../common.
 */
#define _POSIX_C_SOURCE 200809L

#include <pthread.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "native_app_common.h"

#define MAX_DURATION_SEC 60L
#define MAX_THREADS 64L

static volatile sig_atomic_t g_stop = 0;

static void on_signal(int signo)
{
    (void)signo;
    g_stop = 1;
}

typedef struct {
    long index;
    long intensity_percent;
    double deadline_sec;
    atomic_ullong *iterations;
} worker_args_t;

/* Busy work that the compiler cannot optimise away. */
static unsigned long long burn_slice(unsigned long long seed, long rounds)
{
    unsigned long long x = seed | 1ULL;
    for (long i = 0; i < rounds; i++) {
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        x *= 0x9E3779B97F4A7C15ULL;
    }
    return x;
}

static void *worker(void *arg)
{
    worker_args_t *args = (worker_args_t *)arg;
    (void)na_pin_thread_to_cpu(args->index); /* best effort */

    /* Duty cycle in 10 ms slices: burn intensity% of each slice,
       sleep the rest. 100% never sleeps. */
    const double slice_sec = 0.010;
    unsigned long long seed = 0x1234567ULL + (unsigned long long)args->index;
    while (!g_stop) {
        double now = na_now_sec();
        if (now >= args->deadline_sec) {
            break;
        }
        double slice_end = now + slice_sec;
        if (slice_end > args->deadline_sec) {
            slice_end = args->deadline_sec;
        }
        double burn_until =
            now + (slice_end - now) * (double)args->intensity_percent / 100.0;
        while (!g_stop && na_now_sec() < burn_until) {
            seed = burn_slice(seed, 2000);
            atomic_fetch_add_explicit(args->iterations, 1,
                                      memory_order_relaxed);
        }
        double remaining_ms = (slice_end - na_now_sec()) * 1000.0;
        if (remaining_ms > 0.5 && !g_stop) {
            na_sleep_ms((long)remaining_ms);
        }
    }
    /* Keep the result observable so the loop is not dead code. */
    if (seed == 0xDEADBEEFULL) {
        fputs("unreachable\n", stderr);
    }
    return NULL;
}

static void usage(FILE *out)
{
    fprintf(out,
            "usage: cpu_burnout [--duration-sec N] [--threads N] "
            "[--intensity-percent N]\n"
            "  --duration-sec       1..%ld (default 5)\n"
            "  --threads            1..%ld, capped at online CPUs "
            "(default 1)\n"
            "  --intensity-percent  1..100 (default 100)\n",
            MAX_DURATION_SEC, MAX_THREADS);
}

int main(int argc, char **argv)
{
    long duration_sec = 5;
    long threads = 1;
    long intensity = 100;

    for (int i = 1; i < argc; i++) {
        long *target = NULL;
        if (strcmp(argv[i], "--duration-sec") == 0) {
            target = &duration_sec;
        } else if (strcmp(argv[i], "--threads") == 0) {
            target = &threads;
        } else if (strcmp(argv[i], "--intensity-percent") == 0) {
            target = &intensity;
        } else if (strcmp(argv[i], "--help") == 0 ||
                   strcmp(argv[i], "-h") == 0) {
            usage(stdout);
            return 0;
        } else {
            fprintf(stderr, "cpu_burnout: unknown argument %s\n", argv[i]);
            usage(stderr);
            return 2;
        }
        if (i + 1 >= argc || na_parse_long(argv[++i], target) != 0) {
            fprintf(stderr, "cpu_burnout: bad value for %s\n", argv[i - 1]);
            return 2;
        }
    }

    /* Hard safety caps: reject, never silently clamp duration. */
    if (duration_sec < 1 || duration_sec > MAX_DURATION_SEC) {
        fprintf(stderr, "cpu_burnout: --duration-sec must be 1..%ld\n",
                MAX_DURATION_SEC);
        return 2;
    }
    if (threads < 1 || threads > MAX_THREADS) {
        fprintf(stderr, "cpu_burnout: --threads must be 1..%ld\n",
                MAX_THREADS);
        return 2;
    }
    if (intensity < 1 || intensity > 100) {
        fprintf(stderr,
                "cpu_burnout: --intensity-percent must be 1..100\n");
        return 2;
    }
    long cpus = na_online_cpus();
    if (threads > cpus) {
        threads = cpus; /* documented cap at online CPUs */
    }

    struct sigaction action;
    memset(&action, 0, sizeof(action));
    action.sa_handler = on_signal;
    sigemptyset(&action.sa_mask);
    sigaction(SIGTERM, &action, NULL);
    sigaction(SIGINT, &action, NULL);

    atomic_ullong iterations;
    atomic_init(&iterations, 0);

    double started = na_now_sec();
    double deadline = started + (double)duration_sec;

    pthread_t *tids = calloc((size_t)threads, sizeof(pthread_t));
    worker_args_t *args = calloc((size_t)threads, sizeof(worker_args_t));
    if (tids == NULL || args == NULL) {
        fprintf(stderr, "cpu_burnout: out of memory\n");
        return 1;
    }
    long created = 0;
    for (long i = 0; i < threads; i++) {
        args[i].index = i;
        args[i].intensity_percent = intensity;
        args[i].deadline_sec = deadline;
        args[i].iterations = &iterations;
        if (pthread_create(&tids[i], NULL, worker, &args[i]) != 0) {
            fprintf(stderr, "cpu_burnout: pthread_create failed\n");
            g_stop = 1;
            break;
        }
        created++;
    }
    for (long i = 0; i < created; i++) {
        pthread_join(tids[i], NULL);
    }
    double elapsed = na_now_sec() - started;

    struct timespec cpu_ts;
    double cpu_time = elapsed;
    if (clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &cpu_ts) == 0) {
        cpu_time = (double)cpu_ts.tv_sec + (double)cpu_ts.tv_nsec / 1e9;
    }

    char result[512];
    snprintf(result, sizeof(result),
             "{\"app\":\"cpu_burnout\",\"status\":\"%s\","
             "\"duration_sec\":%.3f,\"threads\":%ld,"
             "\"intensity_percent\":%ld,\"iterations\":%llu,"
             "\"cpu_time_sec\":%.3f}",
             g_stop ? "stopped" : "finished", elapsed, created, intensity,
             (unsigned long long)atomic_load(&iterations), cpu_time);
    na_emit_result_json(result);

    free(tids);
    free(args);
    return created == threads ? 0 : 1;
}
