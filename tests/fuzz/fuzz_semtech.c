/*
 * fuzz_semtech.c - fuzz target for the decoders (libFuzzer, "make fuzz").
 *
 * The fuzzer calls this function with many inputs. A read outside a buffer or
 * a false invariant stops the program, and the fuzzer stores the input.
 */
#include "dls/base64.h"

#include <stdio.h>
#include <stdlib.h>

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size);

static void require(int condition, const char *text)
{
    if (!condition) {
        fprintf(stderr, "false invariant: %s\n", text);
        abort();
    }
}

static void check_base64(const uint8_t *data, size_t size)
{
    static uint8_t out[255];
    size_t out_len = 0;
    enum dls_base64_status status = dls_base64_decode(data, size, out, sizeof out, &out_len);
    require(status <= DLS_BASE64_NO_SPACE, "base64: status in range");
    require(out_len <= sizeof out, "base64: length in range");
    require(status == DLS_BASE64_OK || out_len == 0, "base64: no length with an error");
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size)
{
    check_base64(data, size);
    return 0;
}
