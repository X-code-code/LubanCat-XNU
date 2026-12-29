// AArch64 UEFI 2.x read-only CPU architectural feature probe.
// Only uses firmware ConOut and reads architectural identification/state registers.
// Deliberately omits filesystem access, ExitBootServices, SMP takeover, and any register writes.
typedef unsigned long long U64;
typedef unsigned short U16;
typedef struct Console Console;
struct Console {
    void *reset;
    U64 (*output)(Console *, const U16 *);
};
typedef struct {
    unsigned char hdr[24];
    U16 *vendor;
    unsigned revision;
    void *console_in_handle, *console_in, *console_out_handle;
    Console *console_out;
} SystemTable;
_Static_assert(__builtin_offsetof(SystemTable, console_out) == 64, "UEFI 64-bit ConOut");
_Static_assert(__builtin_offsetof(Console, output) == 8, "UEFI OutputString");

static U64 print_hex(Console *out, const U16 *label, U64 value) {
    U16 text[19] = {0};
    for (unsigned i = 0; i < 16; ++i)
        text[i] = L"0123456789abcdef"[(value >> (60 - i * 4)) & 15];
    text[16] = '\r';
    text[17] = '\n';
    U64 status = out->output(out, label);
    return status ? status : out->output(out, text);
}

#define REPORT_ENC(name, enc) do { \
    U64 value; \
    __asm__ volatile ("mrs %0, " enc : "=r"(value)); \
    U64 status = print_hex(out, L"Catintosh " name L" 0x", value); \
    if (status) return status; \
} while (0)

#define REPORT(reg) REPORT_ENC(#reg, #reg)

// Note: efi_main runs on the boot CPU (BSP) only. Comparing all 8 cores (A55 + A76)
// requires a separate per-core EL1/EL2 collector (e.g., SMP helper or EL1 module).
U64 efi_main(void *image, SystemTable *table) {
    (void)image;
    if (!table || !table->console_out || !table->console_out->output)
        return (1ULL << 63) | 2; // EFI_INVALID_PARAMETER
    Console *out = table->console_out;
    U64 status = out->output(out, L"CatintoshProbe: BSP read-only CPU ID dump\r\n");
    if (status) return status;

    U64 current_el = 0;
    __asm__ volatile ("mrs %0, CurrentEL" : "=r"(current_el));
    status = print_hex(out, L"Catintosh CurrentEL 0x", current_el);
    if (status) return status;

    REPORT(MPIDR_EL1);
    REPORT(MIDR_EL1);
    REPORT(REVIDR_EL1);
    REPORT(ID_AA64PFR0_EL1);
    REPORT(ID_AA64PFR1_EL1);
    REPORT(ID_AA64ISAR0_EL1);
    REPORT(ID_AA64ISAR1_EL1);
    // Numeric encoding for ID_AA64ISAR2_EL1 (Op0=3 Op1=0 CRn=0 CRm=6 Op2=2) for older toolchains.
    REPORT_ENC("ID_AA64ISAR2_EL1", "S3_0_C0_C6_2");
    REPORT(ID_AA64MMFR0_EL1);
    REPORT(ID_AA64MMFR1_EL1);
    REPORT(ID_AA64MMFR2_EL1);
    REPORT(ID_AA64DFR0_EL1);
    REPORT(CTR_EL0);
    // Linux derives effective CTR.IDC from the cache levels of unification.
    REPORT(CLIDR_EL1);
    REPORT(DCZID_EL0);
    REPORT(CNTFRQ_EL0);
    REPORT(SCTLR_EL1);
    REPORT(TCR_EL1);
    if (((current_el >> 2) & 3ULL) == 2ULL) {
        REPORT(HCR_EL2);
        REPORT(SCTLR_EL2);
        REPORT(TCR_EL2);
    }
    return 0;
}
