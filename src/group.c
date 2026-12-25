/*
 * group.c - sort things by the identifier of their gateway.
 */
#include "dls/group.h"

#include <stdlib.h>
#include <string.h>

static int compare_members(const void *left, const void *right)
{
    const struct dls_member *a = left;
    const struct dls_member *b = right;
    int result = memcmp(a->gateway, b->gateway, sizeof a->gateway);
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
    while (end < count &&
           memcmp(members[end].gateway, members[start].gateway, sizeof members[end].gateway) == 0) {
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
