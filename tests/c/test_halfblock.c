/* C7: how often a half-block (the four sectors fed by one 32-bit half of h2) covers a key that
 * was never added, measured with the library's constants and real XXH3 output, against the
 * model the sizing tables are built on: independent, uniform bits.
 *
 * A trial is one block holding `load` keys, added with rbf_blocked_add. Each trial is then asked
 * about `probes` other keys, and the low and the high half are counted separately (each has its
 * own four constants). The sizes below give at least 100,000 covered probes per half and enough
 * trials that one standard deviation of the measured ratio is about 0.3 %, a fifth of the band. */
#include <pthread.h>

typedef struct {
    unsigned s, load;
    double model; /* six digits from tools/gen_sizing.py: sector_moment(s, s * load) ** 4 */
    uint64_t trials, probes;
} cover_point;

static const cover_point COVER_POINTS[6] = {
    {1, 30, 0.0200996, 40000, 200},     {1, 53, 0.102613, 40000, 64},      {2, 17, 0.000891608, 40000, 4500},
    {2, 25, 0.00792094, 40000, 500},    {3, 12, 4.588e-05, 200000, 14000}, {3, 16, 0.000523641, 100000, 2800},
};

/* E[(D/64)^s]^4, D being the number of distinct bits set in a 64-bit sector after s x load
 * uniform throws: the occupancy distribution, one throw at a time. */
static double cover_model(unsigned s, unsigned load) {
    double p[65] = {1.0}, moment = 0.0;
    for (unsigned t = 0; t < s * load; t++) {
        for (int d = 64; d >= 1; d--) p[d] = p[d] * (d / 64.0) + p[d - 1] * ((65 - d) / 64.0);
        p[0] = 0.0;
    }
    for (int d = 1; d <= 64; d++) {
        double all = 1.0;
        for (unsigned i = 0; i < s; i++) all *= d / 64.0;
        moment += p[d] * all;
    }
    return moment * moment * moment * moment;
}

typedef struct {
    const cover_point *point;
    uint64_t seed, first, last;          /* trials [first, last) */
    uint64_t low, high, whole, disagree; /* covered probes per half; both; contains() saying otherwise */
} cover_job;

static int cover_half(const uint64_t *block, uint64_t h2, unsigned first, unsigned s) {
    for (unsigned j = first; j < first + 4; j++) {
        uint64_t mask = rbf_blocked_mask(rbf_blocked_half(h2, j), j, s);
        if ((block[j] & mask) != mask) return 0;
    }
    return 1;
}

#define COVER_CHUNK 512

static void *cover_worker(void *arg) {
    cover_job *job = arg;
    const cover_point *pt = job->point;
    uint64_t keys[COVER_CHUNK];
    rbf_pair pairs[COVER_CHUNK];
    for (uint64_t trial = job->first; trial < job->last; trial++) {
        uint64_t block[8] = {0};
        for (unsigned i = 0; i < pt->load; i++) keys[i] = (trial << 20) | i;
        rbf_hash_fixed((const uint8_t *)keys, 8, pt->load, job->seed, RBF_DOMAIN_INT, pairs);
        for (unsigned i = 0; i < pt->load; i++) rbf_blocked_add(block, 1, pt->s, pairs[i]);
        for (uint64_t done = 0; done < pt->probes; done += COVER_CHUNK) {
            size_t n = pt->probes - done < COVER_CHUNK ? (size_t)(pt->probes - done) : COVER_CHUNK;
            for (size_t i = 0; i < n; i++) keys[i] = (UINT64_C(1) << 62) | (trial << 20) | (done + i);
            rbf_hash_fixed((const uint8_t *)keys, 8, n, job->seed, RBF_DOMAIN_INT, pairs);
            for (size_t i = 0; i < n; i++) {
                int low = cover_half(block, pairs[i].h2, 0, pt->s), high = cover_half(block, pairs[i].h2, 4, pt->s);
                job->low += (uint64_t)low;
                job->high += (uint64_t)high;
                job->whole += (uint64_t)(low && high);
                /* The halves are the library's own answer, checked on the first chunk of every trial. */
                if (done == 0) job->disagree += (uint64_t)(rbf_blocked_contains(block, 1, pt->s, pairs[i]) != (low && high));
            }
        }
    }
    return NULL;
}

#define COVER_THREADS 4

/* Sums over four slices of the trials, so the result does not depend on the scheduling. */
static cover_job cover_measure(const cover_point *pt, uint64_t seed) {
    pthread_t threads[COVER_THREADS];
    cover_job jobs[COVER_THREADS], total = {.point = pt, .seed = seed, .last = pt->trials};
    for (unsigned t = 0; t < COVER_THREADS; t++) {
        jobs[t] = (cover_job){.point = pt, .seed = seed, .first = pt->trials * t / COVER_THREADS,
                              .last = pt->trials * (t + 1) / COVER_THREADS};
        if (pthread_create(&threads[t], NULL, cover_worker, &jobs[t]) != 0) abort();
    }
    for (unsigned t = 0; t < COVER_THREADS; t++) {
        pthread_join(threads[t], NULL);
        total.low += jobs[t].low;
        total.high += jobs[t].high;
        total.whole += jobs[t].whole;
        total.disagree += jobs[t].disagree;
    }
    return total;
}

TEST(coverage_model_equals_the_sizing_generator) {
    for (int i = 0; i < 6; i++) {
        const cover_point *pt = &COVER_POINTS[i];
        double ratio = cover_model(pt->s, pt->load) / pt->model;
        CHECK(ratio > 1 - 2e-5 && ratio < 1 + 2e-5); /* the literals carry six digits */
    }
    CHECK(cover_model(1, 0) == 0.0);                         /* an empty block covers nothing */
    CHECK(cover_model(1, 1) == 1.0 / (64.0 * 64 * 64 * 64)); /* one key: one bit in each of 4 sectors */
}

TEST(half_block_coverage_is_within_one_and_a_half_percent_of_the_model) {
    for (int i = 0; i < 6; i++) {
        const cover_point *pt = &COVER_POINTS[i];
        cover_job got = cover_measure(pt, (uint64_t)i);
        double expected = cover_model(pt->s, pt->load) * (double)pt->trials * (double)pt->probes;
        double low = (double)got.low / expected, high = (double)got.high / expected;
        printf("     s=%u load=%u: low half %.4f, high half %.4f of the model (%llu and %llu covered)\n", pt->s,
               pt->load, low, high, (unsigned long long)got.low, (unsigned long long)got.high);
        CHECK(pt->trials >= 40000);
        CHECK(got.low >= 100000 && got.high >= 100000);
        CHECK(low >= 0.985 && low <= 1.015);
        CHECK(high >= 0.985 && high <= 1.015);
        CHECK_EQ(got.disagree, 0);
        if (i == 1) CHECK(got.whole > 20000); /* load 53: about 1 % of probes are covered in both halves */
    }
}

static void run_halfblock_tests(void) {
    RUN(coverage_model_equals_the_sizing_generator);
    if (getenv("RBF_STATS") != NULL) {
        RUN(half_block_coverage_is_within_one_and_a_half_percent_of_the_model);
    } else {
        printf("skip half_block_coverage_is_within_one_and_a_half_percent_of_the_model "
               "(set RBF_STATS=1; 3.3e9 hashes, too slow under a sanitizer or valgrind)\n");
    }
}
