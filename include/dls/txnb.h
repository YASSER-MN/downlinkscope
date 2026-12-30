/*
 * txnb.h - compare the orders that a gateway accepted with the packets that it
 * transmitted, from its own reports ("txnb"). The rules are in docs/spec/SPEC.md,
 * section 11.
 */
#ifndef DLS_TXNB_H
#define DLS_TXNB_H

#include "dls/link.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* The reports of one gateway. The two sums are for the time after the first report. */
struct dls_transmitted {
    uint8_t gateway[DLS_GATEWAY_SIZE]; /* the first field: it is the key of a search */
    size_t reports;
    int64_t first_us;
    int64_t last_us;
    uint64_t accepted;
    uint64_t txnb;
};

/*
 * After dls_linker_finish(). One element for each gateway that has two reports or
 * more, all with a txnb, in the order of the identifier. The caller frees *list,
 * which is NULL if *count is 0. false: no memory, and there is nothing to free.
 */
bool dls_transmitted_list(const struct dls_linker *linker, struct dls_transmitted **list,
                          size_t *count);

#endif /* DLS_TXNB_H */
