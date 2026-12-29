// SPDX-License-Identifier: BSD-2-Clause-Patent
// Catintosh 独立受限 DW 看门狗保活器（0xFEAF0000，RK3588S 约 89.48 s 窗口）。
//
// 安全与边界约束：
// 1. 仅在 boot-arg `cat-wdt-kick=<秒>` > 0 时启动，默认关闭（0）；
// 2. 持续时长硬上限 600 s，到期即停止喂狗，确保真正挂死的系统仍会被硬件复位；
// 3. 仅读取 CR/TORR/CCVR/STAT，仅在 CR.EN=1（固件已武装）时写入 CRR=0x76，绝不改动 CR/TORR；
// 4. 由 bsd_autoconf()（IOKitBSDInit() 之后）无条件调用 cat_wdt_keeper_start_once() 以同时覆盖 rd=md0 与 eMMC root；
//    同时保留强符号 `native_emmc_root_trusted()` 作为幂等入口，但始终返回 0（绝不担保未验证 root）。
#include <stdint.h>

#define CAT_WDT_PHYS     0xFEAF0000ULL
#define CAT_WDT_MAP_SIZE 0x1000UL
#define CAT_WDT_CR_OFF   0x00U
#define CAT_WDT_TORR_OFF 0x04U
#define CAT_WDT_CCVR_OFF 0x08U
#define CAT_WDT_CRR_OFF  0x0CU
#define CAT_WDT_STAT_OFF 0x10U
#define CAT_WDT_CR_EN    0x01U
#define CAT_WDT_RESTART  0x76U
#define CAT_WDT_FEED_MS  5000U
#define CAT_WDT_MAX_SECS 600U

typedef struct {
  uint32_t requested_seconds;
  uint32_t clamped_seconds;
  uint32_t max_feeds;
  uint32_t period_ms;
  int      armed;
} cat_wdt_plan_t;

static inline uint32_t cat_wdt_clamp_seconds(int32_t requested) {
  if (requested <= 0) {
    return 0U;
  }
  uint32_t u = (uint32_t)requested;
  return (u > CAT_WDT_MAX_SECS) ? CAT_WDT_MAX_SECS : u;
}

static inline void cat_wdt_make_plan(int32_t requested, uint32_t cr, cat_wdt_plan_t *out) {
  out->requested_seconds = (requested > 0) ? (uint32_t)requested : 0U;
  out->clamped_seconds = cat_wdt_clamp_seconds(requested);
  out->period_ms = CAT_WDT_FEED_MS;
  out->armed = ((cr & CAT_WDT_CR_EN) != 0U) ? 1 : 0;
  if (!out->armed || out->clamped_seconds == 0U) {
    out->max_feeds = 0U;
  } else {
    out->max_feeds = (out->clamped_seconds * 1000U + CAT_WDT_FEED_MS - 1U) / CAT_WDT_FEED_MS;
  }
}

#ifndef CAT_WDT_HOST_TEST

#include <mach/kern_return.h>
#include <mach/vm_types.h>
#include <pexpert/pexpert.h>
#include <kern/clock.h>
#include <kern/sched_prim.h>
#include <kern/thread.h>
#include <sys/systm.h>

extern vm_offset_t ml_io_map(vm_offset_t phys_addr, vm_size_t size);

static int g_cat_wdt_started = 0;
static volatile uint32_t *g_cat_wdt_regs = 0;
static uint32_t g_cat_wdt_max_feeds = 0;
static uint32_t g_cat_wdt_clamped_secs = 0;

static inline uint32_t cat_wdt_read32(volatile uint32_t *regs, uint32_t byte_off) {
  return regs[byte_off / 4U];
}

static inline void cat_wdt_write_crr_kick(volatile uint32_t *regs) {
  regs[CAT_WDT_CRR_OFF / 4U] = CAT_WDT_RESTART;
  __asm__ volatile("dsb sy" ::: "memory");
}

static void cat_wdt_thread(void *arg, wait_result_t wr) {
  (void)arg;
  (void)wr;
  volatile uint32_t *regs = g_cat_wdt_regs;
  uint32_t max_feeds = g_cat_wdt_max_feeds;
  uint64_t deadline = 0;

  if (!regs || max_feeds == 0U) {
    return;
  }

  for (uint32_t feed = 1U; feed <= max_feeds; ++feed) {
    clock_interval_to_deadline(CAT_WDT_FEED_MS, NSEC_PER_MSEC, &deadline);
    (void)assert_wait_deadline((event_t)&g_cat_wdt_started, THREAD_UNINT, deadline);
    (void)thread_block(THREAD_CONTINUE_NULL);

    uint32_t cr = cat_wdt_read32(regs, CAT_WDT_CR_OFF);
    if ((cr & CAT_WDT_CR_EN) == 0U) {
      printf("cat-wdt: CR.EN cleared (CR=0x%x), stopping keeper\n", cr);
      return;
    }
    uint32_t before = cat_wdt_read32(regs, CAT_WDT_CCVR_OFF);
    cat_wdt_write_crr_kick(regs);
    uint32_t after = cat_wdt_read32(regs, CAT_WDT_CCVR_OFF);
    if (feed <= 3U || (feed % 6U) == 0U || feed == max_feeds) {
      printf("cat-wdt: feed %u/%u: CCVR 0x%08x -> 0x%08x (CR=0x%x STAT=0x%x)\n",
             feed, max_feeds, before, after, cr, cat_wdt_read32(regs, CAT_WDT_STAT_OFF));
    }
  }
  printf("cat-wdt: window %u s completed, stopping keeper (hardware reset expected after ~89.5 s)\n",
         g_cat_wdt_clamped_secs);
}

void cat_wdt_keeper_start_once(void) {
  if (__atomic_exchange_n(&g_cat_wdt_started, 1, __ATOMIC_ACQ_REL) != 0) {
    return;
  }

  int32_t req = 0;
  if (!PE_parse_boot_argn("cat-wdt-kick", &req, sizeof(req)) || req <= 0) {
    return;
  }

  vm_offset_t vaddr = ml_io_map((vm_offset_t)CAT_WDT_PHYS, (vm_size_t)CAT_WDT_MAP_SIZE);
  if (!vaddr) {
    printf("cat-wdt: ml_io_map(0x%llx) failed\n", (unsigned long long)CAT_WDT_PHYS);
    return;
  }

  volatile uint32_t *regs = (volatile uint32_t *)vaddr;
  uint32_t cr = cat_wdt_read32(regs, CAT_WDT_CR_OFF);
  uint32_t torr = cat_wdt_read32(regs, CAT_WDT_TORR_OFF);
  uint32_t ccvr_before = cat_wdt_read32(regs, CAT_WDT_CCVR_OFF);
  uint32_t stat = cat_wdt_read32(regs, CAT_WDT_STAT_OFF);

  cat_wdt_plan_t plan;
  cat_wdt_make_plan(req, cr, &plan);
  if (!plan.armed) {
    printf("cat-wdt: not armed (CR=0x%x TORR=0x%x CCVR=0x%08x STAT=0x%x), leaving untouched\n",
           cr, torr, ccvr_before, stat);
    return;
  }

  /* 立即执行首次喂狗以刷新完整 ~89.48 s 窗口，绝不写 CR/TORR。 */
  cat_wdt_write_crr_kick(regs);
  uint32_t ccvr_after = cat_wdt_read32(regs, CAT_WDT_CCVR_OFF);
  printf("cat-wdt: started (req=%u s clamped=%u s feeds=%u period=%u ms) initial kick CCVR 0x%08x -> 0x%08x (CR=0x%x TORR=0x%x STAT=0x%x)\n",
         plan.requested_seconds, plan.clamped_seconds, plan.max_feeds, plan.period_ms,
         ccvr_before, ccvr_after, cr, torr, stat);

  g_cat_wdt_regs = regs;
  g_cat_wdt_max_feeds = plan.max_feeds;
  g_cat_wdt_clamped_secs = plan.clamped_seconds;

  thread_t thr = THREAD_NULL;
  kern_return_t kr = kernel_thread_start(cat_wdt_thread, 0, &thr);
  if (kr != KERN_SUCCESS || thr == THREAD_NULL) {
    printf("cat-wdt: kernel_thread_start failed: 0x%x (only initial kick issued)\n", (unsigned)kr);
    return;
  }
  thread_deallocate(thr);
}

/* 强符号覆盖 LinkStubs.c 的弱定义：仅顺带启动受限 WDT keeper，返回值始终为 0（绝不伪造 root 信任）。 */
int native_emmc_root_trusted(int32_t dev) {
  (void)dev;
  cat_wdt_keeper_start_once();
  return 0;
}

#endif /* !CAT_WDT_HOST_TEST */
