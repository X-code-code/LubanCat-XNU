/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Offline G1 Mali-G610 minimal identification probe core.
 *
 * Strictly separates:
 *   - OFF (default)
 *   - CHECK_ONLY (prerequisite validation, zero GPU access)
 *   - SIM_READ_ID (single fixed GPU_ID read via fake/simulated backend only)
 *   - HW_POWER_RESET_FORBIDDEN (reserved/rejected; no PMU/CRU/reset/NoC/L2 code)
 *
 * Never dereferences physical addresses. Does not accept arbitrary address,
 * register offset, or read count parameters.
 */
#ifndef CAT_GPU_PROBE_CORE_H
#define CAT_GPU_PROBE_CORE_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define CAT_GPU_PHYS_BASE        UINT64_C(0xFB000000)
#define CAT_GPU_MMIO_SIZE        UINT32_C(0x00200000)
#define CAT_GPU_ID_OFFSET        UINT32_C(0x00000000)
#define CAT_GPU_EXPECTED_PRODUCT UINT32_C(0xA867)
#define CAT_GPU_POWER_DOMAIN_ID  UINT32_C(12)
#define CAT_GPU_MAX_EVIDENCE_AGE_MS UINT32_C(5000)

typedef enum cat_gpu_evidence {
    CAT_EV_UNKNOWN = 0,
    CAT_EV_OK = 1,
    CAT_EV_FAIL = 2,
    CAT_EV_CONFLICT = 3,
    CAT_EV_STALE = 4
} cat_gpu_evidence_t;

typedef enum cat_gpu_probe_mode {
    CAT_GPU_MODE_OFF = 0,
    CAT_GPU_MODE_CHECK_ONLY = 1,
    CAT_GPU_MODE_SIM_READ_ID = 2,
    CAT_GPU_MODE_HW_POWER_RESET_FORBIDDEN = 3
} cat_gpu_probe_mode_t;

/* Bitmask of precondition failure gates. */
enum {
    CAT_GATE_MMIO_RANGE        = 1u << 0,
    CAT_GATE_POWER_DOMAIN      = 1u << 1,
    CAT_GATE_SUPPLY_RAIL       = 1u << 2,
    CAT_GATE_SUPPLY_MATCH      = 1u << 3,
    CAT_GATE_CLOCK_CORE        = 1u << 4,
    CAT_GATE_CLOCK_COREGROUP   = 1u << 5,
    CAT_GATE_CLOCK_STACKS      = 1u << 6,
    CAT_GATE_CLOCK_BUS         = 1u << 7,
    CAT_GATE_BUS_IDLE_RELEASED = 1u << 8,
    CAT_GATE_RESET_DEASSERTED  = 1u << 9,
    CAT_GATE_FW_HANDOFF        = 1u << 10,
    CAT_GATE_EVIDENCE_FRESH    = 1u << 11,
    CAT_GATE_BACKEND_MISSING   = 1u << 12,
    CAT_GATE_BACKEND_NOT_SIM   = 1u << 13,
    CAT_GATE_VOLTAGE_RANGE     = 1u << 14
};

typedef enum cat_gpu_probe_status {
    CAT_GPU_STATUS_NOT_ENABLED = 0,
    CAT_GPU_STATUS_PRECONDITION_OK_NO_READ = 1,
    CAT_GPU_STATUS_PRECONDITION_FAILED = 2,
    CAT_GPU_STATUS_SIMULATED_ID_OK = 3,
    CAT_GPU_STATUS_BAD_ID = 4,
    CAT_GPU_STATUS_TIMEOUT = 5,
    CAT_GPU_STATUS_REPEAT_BLOCKED = 6,
    CAT_GPU_STATUS_FORBIDDEN_PHASE = 7,
    CAT_GPU_STATUS_INVALID_ARG = 8
} cat_gpu_probe_status_t;

typedef struct cat_gpu_prereq {
    uint64_t mmio_base;
    uint32_t mmio_size;
    uint32_t power_domain_id;

    cat_gpu_evidence_t power_domain_on;
    cat_gpu_evidence_t supply_rail_ok;
    uint32_t mali_supply_rail_id;
    uint32_t mem_supply_rail_id;
    uint32_t supply_min_uv;
    uint32_t supply_max_uv;
    uint32_t observed_uv; /* 0 means unknown/not measured */

    cat_gpu_evidence_t clk_core_ready;
    cat_gpu_evidence_t clk_coregroup_ready;
    cat_gpu_evidence_t clk_stacks_ready;
    cat_gpu_evidence_t clk_bus_ready;

    /* Both PMU ack and idle status must be independently evidenced as released. */
    cat_gpu_evidence_t bus_ack_released;
    cat_gpu_evidence_t bus_idle_released;

    cat_gpu_evidence_t reset_deasserted;
    cat_gpu_evidence_t fw_handoff_valid;

    cat_gpu_evidence_t evidence_fresh;
    uint32_t evidence_age_ms;
    uint32_t max_evidence_age_ms;
} cat_gpu_prereq_t;

typedef struct cat_gpu_backend {
    void *ctx;
    int is_simulated; /* Must be 1 for CAT_GPU_MODE_SIM_READ_ID in offline prototype. */
    /* Fixed single read of GPU_ID (offset 0x0). Returns 0 on success, -1 error, -2 timeout. */
    int (*read_gpu_id)(void *ctx, uint32_t *out_id);
} cat_gpu_backend_t;

typedef struct cat_gpu_probe_state {
    int executed;
    uint32_t total_reads;
    uint32_t total_writes; /* Always 0 in G1 probe. */
    cat_gpu_probe_status_t last_status;
} cat_gpu_probe_state_t;

typedef struct cat_gpu_probe_result {
    cat_gpu_probe_status_t status;
    cat_gpu_probe_mode_t mode;
    uint32_t failed_gates;
    int simulated;
    uint32_t read_count;
    uint32_t write_count;
    uint32_t gpu_id;
    uint32_t arch_major;
    uint32_t arch_minor;
    uint32_t arch_rev;
    uint32_t product;
    uint32_t version_major;
    uint32_t version_minor;
    uint32_t version_status;
    char reason[96];
} cat_gpu_probe_result_t;

void cat_gpu_probe_state_init(cat_gpu_probe_state_t *state);
void cat_gpu_prereq_init_unknown(cat_gpu_prereq_t *prereq);

uint32_t cat_gpu_check_prereqs(const cat_gpu_prereq_t *prereq, const char **first_reason);
int cat_gpu_reject_arbitrary_access(uint64_t addr, uint32_t size, uint32_t reg_offset, uint32_t read_count);

cat_gpu_probe_result_t cat_gpu_probe_run(
    cat_gpu_probe_state_t *state,
    cat_gpu_probe_mode_t mode,
    const cat_gpu_prereq_t *prereq,
    const cat_gpu_backend_t *backend);

const char *cat_gpu_status_name(cat_gpu_probe_status_t status);
const char *cat_gpu_mode_name(cat_gpu_probe_mode_t mode);
int cat_gpu_format_log_line(const cat_gpu_probe_result_t *res, char *buf, size_t buf_len);

#ifdef __cplusplus
}
#endif

#endif /* CAT_GPU_PROBE_CORE_H */
