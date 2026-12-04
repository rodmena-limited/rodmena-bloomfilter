/* Planted defect: two threads do a plain |= on one word. TSan must report it. */
#include <pthread.h>
#include <stdint.h>
static uint64_t word;
static void *setter(void *arg) {
    for (int i = 0; i < 100000; i++) word |= (uint64_t)1 << ((uintptr_t)arg + (i & 7));
    return 0;
}
int main(void) {
    pthread_t a, b;
    pthread_create(&a, 0, setter, (void *)0);
    pthread_create(&b, 0, setter, (void *)32);
    pthread_join(a, 0);
    pthread_join(b, 0);
    return word == 0;
}
