/* cpuidleaf: run CPUID for one leaf/subleaf many times on the current CPU
 * and check that it leaves the other general registers alone.
 *
 * Before each CPUID, rsi, rdi and r8-r15 are loaded with known patterns
 * (as register-bound asm operands, so the asm never touches the stack); after
 * it, any register that changed is counted as a clobber. Every call is
 * checked, including the first, whose EAX-EDX are printed. CPUID results
 * that change between calls are also counted (leaves whose output carries the
 * APIC ID differ per CPU, not per call, so they stay constant on one CPU).
 *
 * Build:  gcc -O2 -o cpuidleaf cpuidleaf.c
 * Usage:  taskset -c <cpu> ./cpuidleaf <leaf> <subleaf> <iterations>
 *   e.g.  taskset -c 169 ./cpuidleaf 0x80000006 0 1000
 * Exit 0 = OK, 3 = clobbered or unstable, 2 = bad arguments. A crash
 * (SIGSEGV etc.) means the corruption reached the stack or a return address.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#define NREG 10
static const char *const reg_name[NREG] = {"rsi", "rdi", "r8",  "r9",  "r10",
                                           "r11", "r12", "r13", "r14", "r15"};
static const uint64_t expect[NREG] = {
    0x1111111111111111ull, 0x2222222222222222ull, 0x3333333333333333ull,
    0x4444444444444444ull, 0x5555555555555555ull, 0x6666666666666666ull,
    0x7777777777777777ull, 0x8888888888888888ull, 0x9999999999999999ull,
    0xaaaaaaaaaaaaaaaaull};

struct res {
  uint32_t a, b, c, d;
  uint64_t other[NREG];
};

static void cpuid_checked(uint32_t leaf, uint32_t sub, struct res *r)
{
  register uint64_t rsi __asm__("rsi") = expect[0];
  register uint64_t rdi __asm__("rdi") = expect[1];
  register uint64_t r8 __asm__("r8") = expect[2];
  register uint64_t r9 __asm__("r9") = expect[3];
  register uint64_t r10 __asm__("r10") = expect[4];
  register uint64_t r11 __asm__("r11") = expect[5];
  register uint64_t r12 __asm__("r12") = expect[6];
  register uint64_t r13 __asm__("r13") = expect[7];
  register uint64_t r14 __asm__("r14") = expect[8];
  register uint64_t r15 __asm__("r15") = expect[9];
  uint32_t a = leaf, b, c = sub, d;
  __asm__ __volatile__("cpuid"
                       : "+a"(a), "=b"(b), "+c"(c), "=d"(d), "+r"(rsi),
                         "+r"(rdi), "+r"(r8), "+r"(r9), "+r"(r10), "+r"(r11),
                         "+r"(r12), "+r"(r13), "+r"(r14), "+r"(r15)
                       :
                       : "memory", "cc");
  r->a = a;
  r->b = b;
  r->c = c;
  r->d = d;
  uint64_t got[NREG] = {rsi, rdi, r8, r9, r10, r11, r12, r13, r14, r15};
  for (int i = 0; i < NREG; i++) r->other[i] = got[i];
}

static int parse_u32(const char *s, uint32_t *out)
{
  char *end;
  errno = 0;
  unsigned long long v = strtoull(s, &end, 0);
  if (errno || end == s || *end || s[0] == '-' || v > UINT32_MAX) return -1;
  *out = (uint32_t)v;
  return 0;
}

int main(int argc, char **argv)
{
  uint32_t leaf, sub;
  char *end;
  if (argc != 4 || parse_u32(argv[1], &leaf) || parse_u32(argv[2], &sub)) {
    fprintf(stderr, "usage: %s <leaf> <subleaf> <iterations>\n", argv[0]);
    return 2;
  }
  errno = 0;
  long long iters = strtoll(argv[3], &end, 0);
  if (errno || end == argv[3] || *end || iters < 1) {
    fprintf(stderr, "iterations must be a positive integer\n");
    return 2;
  }

  struct res first, r;
  long long clobbers = 0, unstable = 0;
  for (long long k = 0; k < iters; k++) {
    cpuid_checked(leaf, sub, k ? &r : &first);
    const struct res *x = k ? &r : &first;
    for (int j = 0; j < NREG; j++)
      if (x->other[j] != expect[j]) {
        if (clobbers < 10)
          fprintf(stderr, "call %lld: %s = %016" PRIx64 "\n", k, reg_name[j],
                  x->other[j]);
        clobbers++;
      }
    if (k && (r.a != first.a || r.b != first.b || r.c != first.c ||
              r.d != first.d))
      unstable++;
  }
  printf("leaf 0x%x sub %u eax %08x ebx %08x ecx %08x edx %08x clobbers %lld "
         "unstable %lld\n",
         leaf, sub, first.a, first.b, first.c, first.d, clobbers, unstable);
  return (clobbers || unstable) ? 3 : 0;
}
