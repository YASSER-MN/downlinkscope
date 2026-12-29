/*
 * group.c - compare the identifiers of gateways, and sort things by them.
 */
#include "dls/group.h"

#include <stdlib.h>
#include <string.h>

bool dls_same_gateway(const uint8_t *a, const uint8_t *b)
{
    return memcmp(a, b, DLS_GATEWAY_SIZE) == 0;
}

int dls_compare_gateway(const void *key, const void *item)
{
    return memcmp(key, item, DLS_GATEWAY_SIZE);
}

static int compare_members(const void *left, const void *right)
{
    const struct dls_member *a = left;
    const struct dls_member *b = right;
    int result = dls_compare_gateway(a->gateway, b->gateway);
    return result != 0 ? result : (a->index > b->index) - (a->index < b->index);
}

void dls_group_sort(struct dls_member *members, size_t count)
{
    if (count > 0) {
        qsort(members, count, sizeof *members, compare_members);
    }
}

size_t dls_group_end(const struct dls_member *members, size_t count, size_t start)
{
    size_t end = start;
    while (end < count && dls_same_gateway(members[end].gateway, members[start].gateway)) {
        end++;
    }
    return end;
}

size_t dls_group_count(const struct dls_member *members, size_t count)
{
    size_t groups = 0;
    for (size_t start = 0; start < count; start = dls_group_end(members, count, start)) {
        groups++;
    }
    return groups;
}
