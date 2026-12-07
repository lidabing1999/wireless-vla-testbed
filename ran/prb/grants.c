#include "grants.h"
#include "dapp.h"
#include <fcntl.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

enum { CAPACITY = 131072 };
typedef struct {
    uint64_t sequence, mono_ns, policy;
    wvla_ul_grant grant;
} entry;
typedef struct {
    uint64_t magic, capacity;
    _Atomic uint64_t published;
    entry slots[CAPACITY];
} trace;

_Static_assert(sizeof(entry) == 80, "grant trace ABI");
static trace *ring;
int wvla_grants_enabled;

/* One MAC scheduler writes this ring. The consumer verifies its sequence range.
 * No formatting, allocation, locks or file writes in the per-slot hook. */
__attribute__((constructor)) static void open_trace(void)
{
    const char *path = getenv("WVLA_GRANT_TRACE");
    if (!path || !*path) return;
    int fd = open(path, O_CREAT | O_EXCL | O_RDWR | O_CLOEXEC, 0644);
    if (fd < 0 || ftruncate(fd, sizeof(trace)) < 0) {
        perror("WVLA grant trace");
        exit(EXIT_FAILURE);
    }
    ring = mmap(NULL, sizeof(trace), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (ring == MAP_FAILED) { perror("WVLA grant mmap"); exit(EXIT_FAILURE); }
    ring->capacity = CAPACITY;
    ring->magic = UINT64_C(0x31544e4152474c55);
    wvla_grants_enabled = 1;
}

void wvla_record_grant(wvla_ul_grant grant)
{
    uint64_t n = atomic_load_explicit(&ring->published, memory_order_relaxed);
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    ring->slots[n % CAPACITY] = (entry){n + 1, (uint64_t)now.tv_sec * 1000000000 + now.tv_nsec,
                                        wvla_prb_policy(grant.rnti), grant};
    atomic_store_explicit(&ring->published, n + 1, memory_order_release);
}
