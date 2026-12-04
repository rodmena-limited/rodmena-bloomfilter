/* Planted defect: writes one byte past a heap block. ASan must report it. */
#include <stdlib.h>
int main(int argc, char **argv) {
    (void)argv;
    volatile char *p = malloc(16);
    p[15 + argc] = 1;
    free((void *)p);
    return 0;
}
