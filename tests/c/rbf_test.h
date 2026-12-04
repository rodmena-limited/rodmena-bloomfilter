/* Minimal C test harness: no dependencies. A failed CHECK prints
 * "FAIL file:line: expression" and the process exits non-zero. */
#ifndef RBF_TEST_H
#define RBF_TEST_H
#include <stdio.h>
#include <stdint.h>
#include <string.h>

static int rbf_t_fail, rbf_t_checks, rbf_t_tests;
static const char *rbf_t_filter;

#define CHECK(c) do { rbf_t_checks++; if (!(c)) { rbf_t_fail++; \
    fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #c); } } while (0)

#define CHECK_EQ(a, b) do { rbf_t_checks++; \
    unsigned long long a_ = (unsigned long long)(a), b_ = (unsigned long long)(b); \
    if (a_ != b_) { rbf_t_fail++; \
        fprintf(stderr, "FAIL %s:%d: %s == %s (got %llu / 0x%llx, want %llu / 0x%llx)\n", \
                __FILE__, __LINE__, #a, #b, a_, a_, b_, b_); } } while (0)

#define TEST(name) static void name(void)

#define RUN(name) do { \
    if (!rbf_t_filter || strstr(#name, rbf_t_filter)) { \
        int f0_ = rbf_t_fail; rbf_t_tests++; name(); \
        printf("%s %s\n", rbf_t_fail == f0_ ? "ok  " : "FAIL", #name); } } while (0)

#endif
