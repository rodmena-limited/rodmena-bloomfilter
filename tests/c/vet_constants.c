/* Vetting rule for the Blocked filter's sector constants (SPEC 3.3).
 *
 * usage: vet_constants W C0 C1 C2 C3      (W in {32, 26, 20}; constants in hex)
 *
 * For one half-block (four sectors sharing one 32-bit x) and one 6-bit field
 * of width-W products, enumerates every x in [0, 2^W) and measures how far the
 * joint distribution of sector positions is from uniform:
 *     V = cells * sum(p^2) - 1        (0 for a perfectly uniform joint)
 * over all sector pairs (64^2 cells) and triples (64^3 cells).
 * Prints "pairs=<max V> triples=<max V>". Standalone: not part of the library.
 *
 * The x range is split over VET_THREADS threads (default: online CPUs, at
 * most 8), each with private histograms that are summed at the end, so the
 * result does not depend on the thread count. */
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#define PAIR_CELLS (64 * 64)
#define TRIPLE_CELLS (64 * 64 * 64)
#define MAX_THREADS 8

static const int PAIRS[6][2] = {{0, 1}, {0, 2}, {0, 3}, {1, 2}, {1, 3}, {2, 3}};
static const int TRIPLES[4][3] = {{0, 1, 2}, {0, 1, 3}, {0, 2, 3}, {1, 2, 3}};

typedef struct {
    uint64_t first, last; /* x in [first, last) */
    uint32_t c[4], mask;
    int shift;
    uint32_t (*pair_hist)[PAIR_CELLS];     /* [6] */
    uint32_t (*triple_hist)[TRIPLE_CELLS]; /* [4] */
} job;

static void *count(void *arg) {
    job *j = arg;
    for (uint64_t x = j->first; x < j->last; x++) {
        uint32_t t[4];
        for (int i = 0; i < 4; i++) t[i] = (((uint32_t)x * j->c[i]) & j->mask) >> j->shift;
        for (int k = 0; k < 6; k++) j->pair_hist[k][t[PAIRS[k][0]] * 64 + t[PAIRS[k][1]]]++;
        for (int k = 0; k < 4; k++)
            j->triple_hist[k][(t[TRIPLES[k][0]] * 64 + t[TRIPLES[k][1]]) * 64 + t[TRIPLES[k][2]]]++;
    }
    return NULL;
}

static double excess(const uint64_t *hist, size_t cells, double n) {
    long double sum = 0;
    for (size_t i = 0; i < cells; i++) {
        long double p = hist[i] / (long double)n;
        sum += p * p;
    }
    return (double)(cells * sum - 1);
}

int main(int argc, char **argv) {
    if (argc != 6) {
        fprintf(stderr, "usage: vet_constants W C0 C1 C2 C3\n");
        return 2;
    }
    int w = atoi(argv[1]);
    if (w != 32 && w != 26 && w != 20) return 2;
    long threads = getenv("VET_THREADS") ? atol(getenv("VET_THREADS")) : sysconf(_SC_NPROCESSORS_ONLN);
    if (threads < 1) threads = 1;
    if (threads > MAX_THREADS) threads = MAX_THREADS;

    const uint64_t n = (uint64_t)1 << w;
    job jobs[MAX_THREADS];
    pthread_t ids[MAX_THREADS];
    for (long t = 0; t < threads; t++) {
        job *j = &jobs[t];
        j->first = n / (uint64_t)threads * (uint64_t)t;
        j->last = t == threads - 1 ? n : n / (uint64_t)threads * (uint64_t)(t + 1);
        for (int i = 0; i < 4; i++) j->c[i] = (uint32_t)strtoul(argv[2 + i], NULL, 16);
        j->mask = w == 32 ? 0xffffffffu : (((uint32_t)1 << w) - 1);
        j->shift = w - 6;
        j->pair_hist = calloc(6, sizeof *j->pair_hist);
        j->triple_hist = calloc(4, sizeof *j->triple_hist);
        if (!j->pair_hist || !j->triple_hist) return 3;
        if (pthread_create(&ids[t], NULL, count, j) != 0) return 3;
    }

    static uint64_t pair_total[6][PAIR_CELLS], triple_total[4][TRIPLE_CELLS];
    for (long t = 0; t < threads; t++) {
        pthread_join(ids[t], NULL);
        for (int k = 0; k < 6; k++)
            for (int i = 0; i < PAIR_CELLS; i++) pair_total[k][i] += jobs[t].pair_hist[k][i];
        for (int k = 0; k < 4; k++)
            for (int i = 0; i < TRIPLE_CELLS; i++) triple_total[k][i] += jobs[t].triple_hist[k][i];
        free(jobs[t].pair_hist);
        free(jobs[t].triple_hist);
    }

    double pmax = 0, tmax = 0;
    for (int k = 0; k < 6; k++) {
        double v = excess(pair_total[k], PAIR_CELLS, (double)n);
        if (v > pmax) pmax = v;
    }
    for (int k = 0; k < 4; k++) {
        double v = excess(triple_total[k], TRIPLE_CELLS, (double)n);
        if (v > tmax) tmax = v;
    }
    printf("pairs=%.6f triples=%.6f\n", pmax, tmax);
    return 0;
}
