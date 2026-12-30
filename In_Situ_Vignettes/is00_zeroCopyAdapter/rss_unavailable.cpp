// Without /proc/self/smaps_rollup, rss_kb() must say "unavailable" (0), so
// that the memory checks are skipped. It once fell back to VmRSS, which is up
// to 1.2 MiB late, and is00 failed with no defect (#307 review).
#define INSITU_SMAPS_ROLLUP "/nonexistent/smaps_rollup"
#include "insitu_harness.h"

int main()
{
    const long kb = insitu::rss_kb();
    std::printf("rss_kb() without smaps_rollup: %ld (0 expected)\n", kb);
    return kb == 0 ? 0 : 1;
}
