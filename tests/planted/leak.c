/* Planted defect: a block is never freed. valgrind must report it. */
#include <stdlib.h>
#include <string.h>
int main(void) {
    char *p = malloc(4096);
    memset(p, 1, 4096);
    p = 0;
    return p != 0;
}
