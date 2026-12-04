/* Planted defect: dereference of a pointer that is NULL on one path.
 * The static analyzer and clang-tidy must report it. */
#include <stddef.h>
int planted(int flag) {
    int value = 7;
    int *p = flag ? &value : NULL;
    return *p;
}
