// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host C++17 fake-backend test runner for the G1 GPU minimal identification probe.
// Never accesses real MMIO, PMU, CRU, NoC, L2, DMA, or firmware.

#include "gpu_probe_core.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>

namespace {

struct FakeBackendStats {
    uint32_t id_reads = 0;
    uint32_t mmio_writes = 0;
    uint32_t pmu_ops = 0;
    uint32_t cru_ops = 0;
    uint32_t reset_ops = 0;
    uint32_t noc_reads = 0;
    uint32_t l2_ops = 0;
    uint32_t dma_ops = 0;
    uint32_t fw_ops = 0;
    uint32_t fake_id_value = 0xA8670005u; // Reference EVB10 sample only; NOT board-measured.
    int return_code = 0;
};

int fakeReadGpuId(void *ctx, uint32_t *out_id) {
    auto *st = static_cast<FakeBackendStats *>(ctx);
    st->id_reads += 1;
    if (st->return_code != 0) {
        return st->return_code;
    }
    if (out_id) {
        *out_id = st->fake_id_value;
    }
    return 0;
}

cat_gpu_prereq_t makeValidSimPrereq() {
    cat_gpu_prereq_t p;
    cat_gpu_prereq_init_unknown(&p);
    p.mmio_base = CAT_GPU_PHYS_BASE;
    p.mmio_size = CAT_GPU_MMIO_SIZE;
    p.power_domain_id = CAT_GPU_POWER_DOMAIN_ID;
    p.power_domain_on = CAT_EV_OK;
    p.supply_rail_ok = CAT_EV_OK;
    p.mali_supply_rail_id = 0x84u; // synthetic sample matching same-rail check
    p.mem_supply_rail_id = 0x84u;
    p.supply_min_uv = 550000u;
    p.supply_max_uv = 950000u;
    p.observed_uv = 750000u; // synthetic sample within constraints
    p.clk_core_ready = CAT_EV_OK;
    p.clk_coregroup_ready = CAT_EV_OK;
    p.clk_stacks_ready = CAT_EV_OK;
    p.clk_bus_ready = CAT_EV_OK;
    p.bus_ack_released = CAT_EV_OK;
    p.bus_idle_released = CAT_EV_OK;
    p.reset_deasserted = CAT_EV_OK;
    p.fw_handoff_valid = CAT_EV_OK;
    p.evidence_fresh = CAT_EV_OK;
    p.evidence_age_ms = 50u;
    p.max_evidence_age_ms = CAT_GPU_MAX_EVIDENCE_AGE_MS;
    return p;
}

void printJson(const std::string &scenario,
               const cat_gpu_probe_result_t &res,
               const FakeBackendStats &stats,
               const char *log_line,
               int arbitrary_rejected = -1) {
    // Minimal clean JSON escaping for log_line trailing newline.
    std::string escaped;
    for (const char *p = log_line; p && *p; ++p) {
        if (*p == '\n') continue;
        if (*p == '"' || *p == '\\') escaped.push_back('\\');
        escaped.push_back(*p);
    }
    std::printf(
        "{"
        "\"scenario\":\"%s\","
        "\"mode\":\"%s\","
        "\"status\":\"%s\","
        "\"simulated\":%s,"
        "\"failed_gates\":%u,"
        "\"gpu_id\":\"0x%08x\","
        "\"read_count\":%u,"
        "\"write_count\":%u,"
        "\"reason\":\"%s\","
        "\"log_line\":\"%s\","
        "\"backend\":{"
        "\"id_reads\":%u,"
        "\"mmio_writes\":%u,"
        "\"pmu_ops\":%u,"
        "\"cru_ops\":%u,"
        "\"reset_ops\":%u,"
        "\"noc_reads\":%u,"
        "\"l2_ops\":%u,"
        "\"dma_ops\":%u,"
        "\"fw_ops\":%u"
        "}",
        scenario.c_str(),
        cat_gpu_mode_name(res.mode),
        cat_gpu_status_name(res.status),
        res.simulated ? "true" : "false",
        res.failed_gates,
        res.gpu_id,
        res.read_count,
        res.write_count,
        res.reason,
        escaped.c_str(),
        stats.id_reads,
        stats.mmio_writes,
        stats.pmu_ops,
        stats.cru_ops,
        stats.reset_ops,
        stats.noc_reads,
        stats.l2_ops,
        stats.dma_ops,
        stats.fw_ops);
    if (arbitrary_rejected >= 0) {
        std::printf(",\"arbitrary_rejected\":%s", arbitrary_rejected ? "true" : "false");
    }
    std::printf("}\n");
}

} // namespace

int main(int argc, char **argv) {
    if (argc < 3 || std::strcmp(argv[1], "--scenario") != 0) {
        std::fprintf(stderr, "usage: %s --scenario <name>\n", argv[0]);
        return 2;
    }
    const std::string sc = argv[2];
    cat_gpu_probe_state_t state;
    cat_gpu_probe_state_init(&state);
    cat_gpu_prereq_t prereq = makeValidSimPrereq();
    FakeBackendStats stats;
    cat_gpu_backend_t backend{&stats, 1, fakeReadGpuId};
    cat_gpu_probe_mode_t mode = CAT_GPU_MODE_SIM_READ_ID;
    int arb_rejected = -1;

    if (sc == "default_off") {
        mode = CAT_GPU_MODE_OFF;
    } else if (sc == "check_only_ok") {
        mode = CAT_GPU_MODE_CHECK_ONLY;
    } else if (sc == "all_unknown") {
        cat_gpu_prereq_init_unknown(&prereq);
    } else if (sc == "supply_mismatch") {
        prereq.mem_supply_rail_id = 0x85u;
    } else if (sc == "voltage_unmeasured") {
        prereq.observed_uv = 0u;
    } else if (sc == "voltage_out_of_range") {
        prereq.observed_uv = 1000000u;
    } else if (sc == "clock_unknown") {
        prereq.clk_stacks_ready = CAT_EV_UNKNOWN;
    } else if (sc == "bus_ack_conflict") {
        prereq.bus_ack_released = CAT_EV_CONFLICT;
    } else if (sc == "reset_unknown") {
        prereq.reset_deasserted = CAT_EV_UNKNOWN;
    } else if (sc == "fw_handoff_missing") {
        prereq.fw_handoff_valid = CAT_EV_UNKNOWN;
    } else if (sc == "evidence_stale") {
        prereq.evidence_age_ms = 6000u;
    } else if (sc == "wrong_mmio_base") {
        prereq.mmio_base = 0xFB100000ULL;
    } else if (sc == "wrong_mmio_size") {
        prereq.mmio_size = 0x100000u;
    } else if (sc == "non_sim_backend_blocked") {
        backend.is_simulated = 0;
    } else if (sc == "sim_id_ok") {
        stats.fake_id_value = 0xA8670005u;
    } else if (sc == "bad_id_zero") {
        stats.fake_id_value = 0x00000000u;
    } else if (sc == "bad_id_all_f") {
        stats.fake_id_value = 0xFFFFFFFFu;
    } else if (sc == "bad_id_wrong_product") {
        stats.fake_id_value = 0x12340005u;
    } else if (sc == "timeout") {
        stats.return_code = -2;
    } else if (sc == "hw_power_reset_forbidden") {
        mode = CAT_GPU_MODE_HW_POWER_RESET_FORBIDDEN;
    } else if (sc == "repeat_call_blocked") {
        (void)cat_gpu_probe_run(&state, CAT_GPU_MODE_SIM_READ_ID, &prereq, &backend);
        // Second call must be blocked with 0 additional reads.
    } else if (sc == "arbitrary_access_rejected") {
        const bool ok1 = cat_gpu_reject_arbitrary_access(0xFD8D8000ULL, CAT_GPU_MMIO_SIZE, 0, 1) == 0;
        const bool ok2 = cat_gpu_reject_arbitrary_access(CAT_GPU_PHYS_BASE, 0x1000u, 0, 1) == 0;
        const bool ok3 = cat_gpu_reject_arbitrary_access(CAT_GPU_PHYS_BASE, CAT_GPU_MMIO_SIZE, 0x20, 1) == 0;
        const bool ok4 = cat_gpu_reject_arbitrary_access(CAT_GPU_PHYS_BASE, CAT_GPU_MMIO_SIZE, 0, 2) == 0;
        const bool ok5 = cat_gpu_reject_arbitrary_access(CAT_GPU_PHYS_BASE, CAT_GPU_MMIO_SIZE, 0, 1) == 1;
        arb_rejected = (ok1 && ok2 && ok3 && ok4 && ok5) ? 1 : 0;
        mode = CAT_GPU_MODE_CHECK_ONLY;
    } else {
        std::fprintf(stderr, "unknown scenario: %s\n", sc.c_str());
        return 3;
    }

    cat_gpu_probe_result_t res = cat_gpu_probe_run(&state, mode, &prereq, &backend);
    char line[256] = {};
    cat_gpu_format_log_line(&res, line, sizeof(line));
    printJson(sc, res, stats, line, arb_rejected);
    return 0;
}
