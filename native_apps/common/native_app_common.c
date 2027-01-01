#define _POSIX_C_SOURCE 200809L
#if defined(__linux__)
#define _GNU_SOURCE
#endif

#include "native_app_common.h"

#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>

#if defined(__linux__)
#include <sched.h>
#elif defined(__QNX__)
#include <sys/neutrino.h>
#endif

double na_now_sec(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec / 1e9;
}

void na_sleep_ms(long ms)
{
    if (ms <= 0) {
        return;
    }
    struct timespec req;
    req.tv_sec = ms / 1000;
    req.tv_nsec = (ms % 1000) * 1000000L;
    while (nanosleep(&req, &req) != 0 && errno == EINTR) {
        /* resume remaining sleep; signal handlers set stop flags
           that callers check between sleeps */
    }
}

long na_online_cpus(void)
{
    long n = sysconf(_SC_NPROCESSORS_ONLN);
    return n > 0 ? n : 1;
}

int na_pin_thread_to_cpu(long cpu_index)
{
    long cpus = na_online_cpus();
    long cpu = ((cpu_index % cpus) + cpus) % cpus;
#if defined(__linux__)
    cpu_set_t set;
    CPU_ZERO(&set);
    CPU_SET((int)cpu, &set);
    return pthread_setaffinity_np(pthread_self(), sizeof(set), &set) == 0
               ? 0
               : -1;
#elif defined(__QNX__)
    /* QNX runmask: one bit per CPU. Best effort only. */
    unsigned runmask = 1u << (unsigned)cpu;
    return ThreadCtl(_NTO_TCTL_RUNMASK, (void *)(uintptr_t)runmask) == 0
               ? 0
               : -1;
#else
    (void)cpu;
    return -1;
#endif
}

int na_parse_long(const char *text, long *out)
{
    if (text == NULL || *text == '\0') {
        return -1;
    }
    char *end = NULL;
    errno = 0;
    long value = strtol(text, &end, 10);
    if (errno != 0 || end == text || *end != '\0') {
        return -1;
    }
    *out = value;
    return 0;
}

void na_emit_result_json(const char *json_line)
{
    fputs(json_line, stdout);
    fputc('\n', stdout);
    fflush(stdout);
}
