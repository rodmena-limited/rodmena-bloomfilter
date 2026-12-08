/* The core as a single translation unit. Order matters only for readability:
 * every file includes rbf_core.h. */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE 1
#endif
#include "core/rbf_core.h"
#include "core/rbf_sys.c"
#include "core/rbf_cpu.c"
#include "core/rbf_hash.c"
#include "core/rbf_params.c"
#include "core/rbf_format.c"
#include "core/rbf_classic.c"
#include "core/rbf_counting.c"
#include "core/rbf_blocked.c"
#include "core/rbf_sysfile.c"
#include "core/rbf_storage.c"
#include "core/rbf_snapfile.c"
#include "core/rbf_scalable.c"
#include "core/rbf_view.c"
#include "core/rbf_var.c"
#include "core/rbf_stats.c"
