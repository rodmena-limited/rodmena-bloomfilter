/* Vetting rule for the Blocked filter's sector constants (SPEC 3.3).
 *
 * usage: vet_constants W C0 C1 C2 C3      (W in {32, 26, 20}; constants in hex)
 *
 * For one half-block (four sectors sharing one 32-bit x) and one 6-bit field
 * of width-W products, enumerates every x in [0, 2^W) and measures how far the
 * joint distribution of sector positions is from uniform:
 *     V = cells * sum(p^2) - 1        (0 for a perfectly uniform joint)
 * over all sector pairs (64^2 cells) and triples (64^3 cells).
 * Prints "pairs=<max V> triples=<max V>". Standalone: not part of the library. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

static uint32_t pair_hist[6][64 * 64];
static uint32_t triple_hist[4][64 * 64 * 64];
static const int PAIRS[6][2] = {{0, 1}, {0, 2}, {0, 3}, {1, 2}, {1, 3}, {2, 3}};
static const int TRIPLES[4][3] = {{0, 1, 2}, {0, 1, 3}, {0, 2, 3}, {1, 2, 3}};

static double excess(const uint32_t *hist, size_t cells, double n) {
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
    uint32_t c[4];
    for (int j = 0; j < 4; j++) c[j] = (uint32_t)strtoul(argv[2 + j], NULL, 16);
    const uint64_t n = (uint64_t)1 << w;
    const uint32_t mask = w == 32 ? 0xffffffffu : (((uint32_t)1 << w) - 1);
    const int shift = w - 6;
    for (uint64_t x = 0; x < n; x++) {
        uint32_t t[4];
        for (int j = 0; j < 4; j++) t[j] = (((uint32_t)x * c[j]) & mask) >> shift;
        for (int k = 0; k < 6; k++) pair_hist[k][t[PAIRS[k][0]] * 64 + t[PAIRS[k][1]]]++;
        for (int k = 0; k < 4; k++)
            triple_hist[k][(t[TRIPLES[k][0]] * 64 + t[TRIPLES[k][1]]) * 64 + t[TRIPLES[k][2]]]++;
    }
    double pmax = 0, tmax = 0;
    for (int k = 0; k < 6; k++) {
        double v = excess(pair_hist[k], 64 * 64, (double)n);
        if (v > pmax) pmax = v;
    }
    for (int k = 0; k < 4; k++) {
        double v = excess(triple_hist[k], 64 * 64 * 64, (double)n);
        if (v > tmax) tmax = v;
    }
    printf("pairs=%.6f triples=%.6f\n", pmax, tmax);
    return 0;
}
