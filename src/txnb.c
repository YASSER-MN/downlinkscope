/*
 * txnb.c - accepted orders and transmitted packets of each gateway.
 */
#include "dls/txnb.h"

#include "dls/group.h"

#include <stdlib.h>
#include <string.h>

/* The reports of one gateway, in the order of the capture. false: one has no txnb. */
static bool add_reports(const struct dls_linker *linker, const struct dls_member *members,
                        size_t count, struct dls_transmitted *line)
{
    *line = (struct dls_transmitted){.reports = count};
    memcpy(line->gateway, members[0].gateway, sizeof line->gateway);
    line->first_us = linker->reports[members[0].index].time_us;
    line->last_us = linker->reports[members[count - 1].index].time_us;
    for (size_t i = 0; i < count; i++) {
        const struct dls_report *report = &linker->reports[members[i].index];
        if (!report->has_txnb) {
            return false;
        }
        line->txnb += i > 0 ? report->txnb : 0; /* the first one is for the time before it */
    }
    return true;
}

/* All the reports, sorted by gateway. NULL: no memory. */
static struct dls_member *sort_reports(const struct dls_linker *linker)
{
    struct dls_member *members = reallocarray(NULL, linker->n_reports, sizeof *members);
    if (members == NULL) {
        return NULL;
    }
    for (size_t i = 0; i < linker->n_reports; i++) {
        members[i].index = (uint32_t)i;
        memcpy(members[i].gateway, linker->reports[i].gateway, sizeof members[i].gateway);
    }
    dls_group_sort(members, linker->n_reports);
    return members;
}

/* The array has place for one line of each gateway. The result: the number of lines. */
static size_t add_gateways(const struct dls_linker *linker, const struct dls_member *members,
                           struct dls_transmitted *lines)
{
    size_t n_lines = 0;
    size_t end = 0;
    for (size_t start = 0; start < linker->n_reports; start = end) {
        end = dls_group_end(members, linker->n_reports, start);
        if (end - start >= 2 &&
            add_reports(linker, &members[start], end - start, &lines[n_lines])) {
            n_lines++;
        }
    }
    return n_lines;
}

static int compare_gateways(const void *key, const void *item)
{
    const struct dls_transmitted *line = item;
    return memcmp(key, line->gateway, sizeof line->gateway);
}

/*
 * The time when the gateway takes the order from its queue. The start of an order
 * without an uplink is not known: the time of its TX_ACK.
 */
static int64_t taken_us(const struct dls_linker *linker, const struct dls_order *order)
{
    if (order->uplink == DLS_NO_INDEX) {
        return order->answer_us;
    }
    return linker->uplinks[order->uplink].time_us + dls_window_lead(linker, order->window) -
           DLS_QUEUE_DELAY_US;
}

static void count_orders(const struct dls_linker *linker, struct dls_transmitted *lines,
                         size_t n_lines)
{
    for (size_t i = 0; i < linker->n_orders; i++) {
        const struct dls_order *order = &linker->orders[i];
        if (!dls_order_accepted(order)) {
            continue;
        }
        const struct dls_transmitted *line =
            bsearch(order->answer_gateway, lines, n_lines, sizeof *lines, compare_gateways);
        int64_t time_us = taken_us(linker, order);
        if (line != NULL && time_us > line->first_us && time_us <= line->last_us) {
            lines[line - lines].accepted++;
        }
    }
}

bool dls_transmitted_list(const struct dls_linker *linker, struct dls_transmitted **list,
                          size_t *count)
{
    *list = NULL;
    *count = 0;
    if (linker->n_reports == 0) {
        return true;
    }
    struct dls_member *members = sort_reports(linker);
    if (members == NULL) {
        return false;
    }
    struct dls_transmitted *lines =
        reallocarray(NULL, dls_group_count(members, linker->n_reports), sizeof *lines);
    if (lines == NULL) {
        free(members);
        return false;
    }
    *count = add_gateways(linker, members, lines);
    free(members);
    if (*count == 0) {
        free(lines);
        return true;
    }
    count_orders(linker, lines, *count);
    *list = lines;
    return true;
}
