/* cpuidleaf: run CPUID for one leaf/subleaf many times on the current CPU.
 * All other general registers are loaded with known patterns before each
 * CPUID and checked afterwards; any change is counted as a clobber.
 *
 * Build:  gcc -O2 -o cpuidleaf cpuidleaf.c
 * Usage:  taskset -c <cpu> ./cpuidleaf <leaf> <subleaf> <iterations>
 *   e.g.  taskset -c 169 ./cpuidleaf 0x80000006 0 1000
 * Exit 0 = OK, 3 = registers clobbered; a crash (SIGSEGV etc.) means the
 * corruption hit the stack or return address. */
#define _GNU_SOURCE
#include <sched.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

struct res { uint32_t a, b, c, d; uint64_t other[9]; };
static void cpuid_guarded(uint32_t leaf, uint32_t sub, struct res *r)
{
  uint64_t out[12];
  __asm__ __volatile__(
    "push %%rbp\n\t"
    "push %%rbx\n\t"
    "push %%r12\n\t" "push %%r13\n\t" "push %%r14\n\t" "push %%r15\n\t"
    "push %%rdi\n\t"                         /* out pointer */
    "movabs $0x1111111111111111, %%rsi\n\t"
    "movabs $0x2222222222222222, %%rbp\n\t"
    "movabs $0x3333333333333333, %%r8\n\t"
    "movabs $0x4444444444444444, %%r9\n\t"
    "movabs $0x5555555555555555, %%r10\n\t"
    "movabs $0x6666666666666666, %%r11\n\t"
    "movabs $0x7777777777777777, %%r12\n\t"
    "movabs $0x8888888888888888, %%r13\n\t"
    "movabs $0x9999999999999999, %%r14\n\t"
    "movabs $0xaaaaaaaaaaaaaaaa, %%r15\n\t"
    "cpuid\n\t"
    "pop %%rdi\n\t"
    "mov %%rsi, 0(%%rdi)\n\t" "mov %%rbp, 8(%%rdi)\n\t" "mov %%r8, 16(%%rdi)\n\t"
    "mov %%r9, 24(%%rdi)\n\t" "mov %%r10, 32(%%rdi)\n\t" "mov %%r11, 40(%%rdi)\n\t"
    "mov %%r12, 48(%%rdi)\n\t" "mov %%r13, 56(%%rdi)\n\t" "mov %%r14, 64(%%rdi)\n\t"
    "mov %%eax, 72(%%rdi)\n\t" "mov %%ebx, 76(%%rdi)\n\t" "mov %%ecx, 80(%%rdi)\n\t" "mov %%edx, 84(%%rdi)\n\t"
    "mov %%r15, 88(%%rdi)\n\t"
    "pop %%r15\n\t" "pop %%r14\n\t" "pop %%r13\n\t" "pop %%r12\n\t"
    "pop %%rbx\n\t" "pop %%rbp\n\t"
    : "+a"(leaf), "+c"(sub) : "D"(out)
    : "rdx", "rsi", "r8", "r9", "r10", "r11", "memory", "cc");
  for (int i = 0; i < 9; i++) r->other[i] = out[i];
  uint32_t *o32 = (uint32_t *)&out[9];
  r->a = o32[0]; r->b = o32[1]; r->c = o32[2]; r->d = o32[3];
  r->other[8] = *(uint64_t *)((char *)out + 88);
}
static const uint64_t expect[9] = {0x1111111111111111ull, 0x2222222222222222ull, 0x3333333333333333ull,
  0x4444444444444444ull, 0x5555555555555555ull, 0x6666666666666666ull, 0x7777777777777777ull,
  0x8888888888888888ull, 0xaaaaaaaaaaaaaaaaull};
int main(int argc, char **argv)
{
  /* cpuidleaf <leaf> <sub> <iters>: one leaf only; exit 3 on clobber, signal on crash */
  uint32_t leaf = strtoul(argv[1], 0, 0), sub = strtoul(argv[2], 0, 0); long it = atol(argv[3]), clob = 0;
  struct res r, f; cpuid_guarded(leaf, sub, &f);
  for (long k = 0; k < it; k++) {
    cpuid_guarded(leaf, sub, &r);
    for (int j = 0; j < 9; j++) if (r.other[j] != expect[j]) clob++;
  }
  printf("leaf 0x%x sub %u eax %08x ebx %08x ecx %08x edx %08x clobbers %ld\n", leaf, sub, f.a, f.b, f.c, f.d, clob);
  return clob ? 3 : 0;
}
