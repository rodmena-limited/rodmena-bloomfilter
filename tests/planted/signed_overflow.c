/* Planted defect: signed integer overflow. UBSan must report it. */
#include <limits.h>
int main(int argc, char **argv) {
    (void)argv;
    volatile int x = INT_MAX;
    x += argc;
    return x == 0;
}
