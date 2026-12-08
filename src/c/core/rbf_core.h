/* rodmena-bloomfilter core: shared definitions.
 *
 * The whole library is compiled as one translation unit (see core_unity.c),
 * so every function is internal. RBF_INTERNAL keeps unused helpers from
 * tripping -Wunused-function. */
#ifndef RBF_CORE_H
#define RBF_CORE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#if !defined(__BYTE_ORDER__) || __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__
#error "rodmena-bloomfilter supports little-endian targets only"
#endif
#if UINTPTR_MAX != UINT64_MAX
#error "rodmena-bloomfilter supports 64-bit targets only"
#endif

#define RBF_INTERNAL static __attribute__((unused))
#define RBF_SCHEME_ID 1
#define RBF_CACHELINE 64

#include "core/rbf_const.h"
#include "core/rbf_sys.h"
#include "core/rbf_cpu.h"
#include "core/rbf_atomic.h"
#include "core/rbf_hash.h"
#include "core/rbf_filter.h"
#include "core/rbf_storage.h"
#include "core/rbf_scalable.h"
#include "core/rbf_view.h"
#include "core/rbf_var.h"

#endif
