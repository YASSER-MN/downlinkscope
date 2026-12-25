/*
 * group.h - sort things by the identifier of their gateway.
 */
#ifndef DLS_GROUP_H
#define DLS_GROUP_H

#include <stddef.h>
#include <stdint.h>

/* The gateway of one element of an array, and the index of this element. */
struct dls_member {
    uint8_t gateway[8];
    uint32_t index;
};

/* By gateway, then by index. */
void dls_group_sort(struct dls_member *members, size_t count);

/* The end of the group that starts at "start": the first member of the next gateway, or count. */
size_t dls_group_end(const struct dls_member *members, size_t count, size_t start);

/* The number of different gateways in a sorted array. */
size_t dls_group_count(const struct dls_member *members, size_t count);

#endif /* DLS_GROUP_H */
