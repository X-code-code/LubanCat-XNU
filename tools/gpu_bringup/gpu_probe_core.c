/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "gpu_probe_core.h"

#include <stdio.h>
#include <string.h>

static void set_reason(char dst[96], const char *msg) {
    if (!msg) {
        dst[0] = '\0';
        return;
    }
    size_t n = strlen(msg);
    if (n >= 96) {
        n = 95;
    }
    memcpy(dst, msg, n);
    dst[n] = '\0';
}

void cat_gpu_probe_state_init(cat_gpu_probe_state_t *state) {
    if (!state) {
        return;
    }
    memset(state, 0, sizeof(*state));
    state->last_status = CAT_GPU_STATUS_NOT_ENABLED;
}

void cat_gpu_prereq_init_unknown(cat_gpu_prereq_t *prereq) {
    if (!prereq) {
        return;
    }
    memset(prereq, 0, sizeof(*prereq));
    prereq->max_evidence_age_ms = CAT_GPU_MAX_EVIDENCE_AGE_MS;
}

uint32_t cat_gpu_check_prereqs(const cat_gpu_prereq_t *p, const char **first_reason) {
    uint32_t gates = 0;
    const char *reason = NULL;

    if (!p) {
        if (first_reason) {
            *first_reason = "prereq_null";
        }
        return CAT_GATE_MMIO_RANGE | CAT_GATE_POWER_DOMAIN | CAT_GATE_SUPPLY_RAIL |
               CAT_GATE_FW_HANDOFF | CAT_GATE_EVIDENCE_FRESH;
    }

    if (p->mmio_base != CAT_GPU_PHYS_BASE || p->mmio_size != CAT_GPU_MMIO_SIZE) {
        gates |= CAT_GATE_MMIO_RANGE;
        if (!reason) reason = "mmio_range_mismatch";
    }
    if (p->power_domain_id != CAT_GPU_POWER_DOMAIN_ID || p->power_domain_on != CAT_EV_OK) {
        gates |= CAT_GATE_POWER_DOMAIN;
        if (!reason) reason = "power_domain_unverified_or_off";
    }
    if (p->supply_rail_ok != CAT_EV_OK) {
        gates |= CAT_GATE_SUPPLY_RAIL;
        if (!reason) reason = "supply_rail_unverified";
    }
    if (p->mali_supply_rail_id == 0 || p->mem_supply_rail_id == 0 ||
        p->mali_supply_rail_id != p->mem_supply_rail_id) {
        gates |= CAT_GATE_SUPPLY_MATCH;
        if (!reason) reason = "mali_mem_supply_mismatch";
    }
    if (p->supply_min_uv == 0 || p->supply_max_uv < p->supply_min_uv ||
        p->observed_uv == 0 || p->observed_uv < p->supply_min_uv || p->observed_uv > p->supply_max_uv) {
        gates |= CAT_GATE_VOLTAGE_RANGE;
        if (!reason) reason = "voltage_unmeasured_or_out_of_range";
    }
    if (p->clk_core_ready != CAT_EV_OK) {
        gates |= CAT_GATE_CLOCK_CORE;
        if (!reason) reason = "clk_core_unverified";
    }
    if (p->clk_coregroup_ready != CAT_EV_OK) {
        gates |= CAT_GATE_CLOCK_COREGROUP;
        if (!reason) reason = "clk_coregroup_unverified";
    }
    if (p->clk_stacks_ready != CAT_EV_OK) {
        gates |= CAT_GATE_CLOCK_STACKS;
        if (!reason) reason = "clk_stacks_unverified";
    }
    if (p->clk_bus_ready != CAT_EV_OK) {
        gates |= CAT_GATE_CLOCK_BUS;
        if (!reason) reason = "clk_bus_unverified";
    }
    if (p->bus_ack_released != CAT_EV_OK || p->bus_idle_released != CAT_EV_OK) {
        gates |= CAT_GATE_BUS_IDLE_RELEASED;
        if (!reason) reason = "bus_idle_or_ack_unverified";
    }
    if (p->reset_deasserted != CAT_EV_OK) {
        gates |= CAT_GATE_RESET_DEASSERTED;
        if (!reason) reason = "reset_state_unverified";
    }
    if (p->fw_handoff_valid != CAT_EV_OK) {
        gates |= CAT_GATE_FW_HANDOFF;
        if (!reason) reason = "fw_handoff_unverified";
    }
    if (p->evidence_fresh != CAT_EV_OK || p->max_evidence_age_ms == 0 ||
        p->evidence_age_ms > p->max_evidence_age_ms) {
        gates |= CAT_GATE_EVIDENCE_FRESH;
        if (!reason) reason = "evidence_stale_or_unknown";
    }

    if (first_reason) {
        *first_reason = reason ? reason : "ok";
    }
    return gates;
}

int cat_gpu_reject_arbitrary_access(uint64_t addr, uint32_t size, uint32_t reg_offset, uint32_t read_count) {
    if (addr != CAT_GPU_PHYS_BASE) return 0;
    if (size != CAT_GPU_MMIO_SIZE) return 0;
    if (reg_offset != CAT_GPU_ID_OFFSET) return 0;
    if (read_count != 1u) return 0;
    return 1;
}

const char *cat_gpu_status_name(cat_gpu_probe_status_t status) {
    switch (status) {
        case CAT_GPU_STATUS_NOT_ENABLED:            return "off";
        case CAT_GPU_STATUS_PRECONDITION_OK_NO_READ:return "precondition_ok_no_read";
        case CAT_GPU_STATUS_PRECONDITION_FAILED:    return "precondition_failed";
        case CAT_GPU_STATUS_SIMULATED_ID_OK:        return "simulated_id_ok";
        case CAT_GPU_STATUS_BAD_ID:                 return "bad_id";
        case CAT_GPU_STATUS_TIMEOUT:                return "timeout";
        case CAT_GPU_STATUS_REPEAT_BLOCKED:         return "repeat_blocked";
        case CAT_GPU_STATUS_FORBIDDEN_PHASE:        return "forbidden_phase";
        case CAT_GPU_STATUS_INVALID_ARG:            return "invalid_arg";
        default:                                    return "unknown";
    }
}

const char *cat_gpu_mode_name(cat_gpu_probe_mode_t mode) {
    switch (mode) {
        case CAT_GPU_MODE_OFF:                      return "off";
        case CAT_GPU_MODE_CHECK_ONLY:               return "check_only";
        case CAT_GPU_MODE_SIM_READ_ID:              return "sim_read_id";
        case CAT_GPU_MODE_HW_POWER_RESET_FORBIDDEN: return "hw_power_reset_forbidden";
        default:                                    return "invalid";
    }
}

static void decode_gpu_id(uint32_t id, cat_gpu_probe_result_t *res) {
    res->gpu_id = id;
    res->arch_major = (id >> 28) & 0xfu;
    res->arch_minor = (id >> 24) & 0xfu;
    res->arch_rev = (id >> 20) & 0xfu;
    res->product = (id >> 16) & 0xffffu; /* full 16-bit prefix 0xa867 matches Mali.cpp */
    res->version_major = (id >> 12) & 0xfu;
    res->version_minor = (id >> 4) & 0xffu;
    res->version_status = id & 0xfu;
}

cat_gpu_probe_result_t cat_gpu_probe_run(
    cat_gpu_probe_state_t *state,
    cat_gpu_probe_mode_t mode,
    const cat_gpu_prereq_t *prereq,
    const cat_gpu_backend_t *backend) {
    cat_gpu_probe_result_t res;
    memset(&res, 0, sizeof(res));
    res.mode = mode;

    if (!state) {
        res.status = CAT_GPU_STATUS_INVALID_ARG;
        set_reason(res.reason, "state_null");
        return res;
    }

    if (mode == CAT_GPU_MODE_OFF) {
        res.status = CAT_GPU_STATUS_NOT_ENABLED;
        state->last_status = res.status;
        set_reason(res.reason, "default_off");
        return res;
    }

    if (mode == CAT_GPU_MODE_HW_POWER_RESET_FORBIDDEN) {
        res.status = CAT_GPU_STATUS_FORBIDDEN_PHASE;
        state->last_status = res.status;
        set_reason(res.reason, "power_and_reset_forbidden_in_g1");
        return res;
    }

    if (mode != CAT_GPU_MODE_CHECK_ONLY && mode != CAT_GPU_MODE_SIM_READ_ID) {
        res.status = CAT_GPU_STATUS_INVALID_ARG;
        state->last_status = res.status;
        set_reason(res.reason, "unknown_mode");
        return res;
    }

    if (state->executed) {
        res.status = CAT_GPU_STATUS_REPEAT_BLOCKED;
        state->last_status = res.status;
        set_reason(res.reason, "single_shot_already_executed");
        return res;
    }

    const char *first_reason = NULL;
    uint32_t gates = cat_gpu_check_prereqs(prereq, &first_reason);
    if (gates != 0) {
        res.status = CAT_GPU_STATUS_PRECONDITION_FAILED;
        res.failed_gates = gates;
        state->executed = 1;
        state->last_status = res.status;
        set_reason(res.reason, first_reason);
        return res;
    }

    if (mode == CAT_GPU_MODE_CHECK_ONLY) {
        res.status = CAT_GPU_STATUS_PRECONDITION_OK_NO_READ;
        state->executed = 1;
        state->last_status = res.status;
        set_reason(res.reason, "prereqs_ok_read_skipped");
        return res;
    }

    /* CAT_GPU_MODE_SIM_READ_ID: simulated backend only in offline G1 prototype. */
    if (!backend || !backend->read_gpu_id) {
        res.status = CAT_GPU_STATUS_PRECONDITION_FAILED;
        res.failed_gates = CAT_GATE_BACKEND_MISSING;
        state->executed = 1;
        state->last_status = res.status;
        set_reason(res.reason, "backend_missing");
        return res;
    }
    if (!backend->is_simulated) {
        res.status = CAT_GPU_STATUS_PRECONDITION_FAILED;
        res.failed_gates = CAT_GATE_BACKEND_NOT_SIM;
        state->executed = 1;
        state->last_status = res.status;
        set_reason(res.reason, "non_simulated_backend_blocked");
        return res;
    }

    res.simulated = 1;
    state->executed = 1; /* Latch BEFORE backend call so failures cannot re-enter. */

    uint32_t raw_id = 0;
    int rc = backend->read_gpu_id(backend->ctx, &raw_id);
    res.read_count = 1u;
    state->total_reads += 1u;
    res.write_count = 0u;

    if (rc == -2) {
        res.status = CAT_GPU_STATUS_TIMEOUT;
        state->last_status = res.status;
        set_reason(res.reason, "backend_read_timeout");
        return res;
    }
    if (rc != 0) {
        res.status = CAT_GPU_STATUS_BAD_ID;
        state->last_status = res.status;
        set_reason(res.reason, "backend_read_error");
        return res;
    }

    decode_gpu_id(raw_id, &res);
    if (raw_id == 0x00000000u || raw_id == 0xFFFFFFFFu) {
        res.status = CAT_GPU_STATUS_BAD_ID;
        state->last_status = res.status;
        set_reason(res.reason, "sentinel_gpu_id");
        return res;
    }
    if (res.product != CAT_GPU_EXPECTED_PRODUCT) {
        res.status = CAT_GPU_STATUS_BAD_ID;
        state->last_status = res.status;
        set_reason(res.reason, "unexpected_product_id");
        return res;
    }

    res.status = CAT_GPU_STATUS_SIMULATED_ID_OK;
    state->last_status = res.status;
    set_reason(res.reason, "simulated_id_match_g610");
    return res;
}

int cat_gpu_format_log_line(const cat_gpu_probe_result_t *res, char *buf, size_t buf_len) {
    if (!res || !buf || buf_len == 0) {
        return -1;
    }
    int n = snprintf(
        buf,
        buf_len,
        "cat-gpu-probe: mode=%s status=%s sim=%d gates=0x%x id=0x%08x reads=%u writes=%u reason=%s\n",
        cat_gpu_mode_name(res->mode),
        cat_gpu_status_name(res->status),
        res->simulated ? 1 : 0,
        res->failed_gates,
        res->gpu_id,
        res->read_count,
        res->write_count,
        res->reason[0] ? res->reason : "none");
    return (n > 0 && (size_t)n < buf_len) ? n : -1;
}
