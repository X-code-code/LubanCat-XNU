// AArch64 UEFI 2.x. Only use the firmware console and read CPU identification registers.
// Deliberately omit filesystem access, ExitBootServices and board register writes.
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

#define REPORT(reg) do { \
    U64 value; \
    __asm__ volatile ("mrs %0, " #reg : "=r"(value)); \
    U64 status = print_hex(out, L"Catintosh " #reg L" 0x", value); \
    if (status) return status; \
} while (0)

U64 efi_main(void *image, SystemTable *table) {
    (void)image;
    if (!table || !table->console_out || !table->console_out->output)
        return (1ULL << 63) | 2; // EFI_INVALID_PARAMETER
    Console *out = table->console_out;
    REPORT(CurrentEL);
    REPORT(MIDR_EL1);
    REPORT(ID_AA64MMFR0_EL1);
    REPORT(ID_AA64ISAR1_EL1);
    REPORT(CNTFRQ_EL0);
    return 0;
}
