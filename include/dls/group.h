/*
 * group.h - compare the identifiers of gateways, and sort things by them.
 */
#ifndef DLS_GROUP_H
#define DLS_GROUP_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define DLS_GATEWAY_SIZE 8 /* bytes of the identifier (EUI) of a gateway */

bool dls_same_gateway(const uint8_t *a, const uint8_t *b);

/* For bsearch() in an array of structures: the identifier of the gateway is their first field. */
int dls_compare_gateway(const void *key, const void *item);

/* The gateway of one element of an array, and the index of this element. */
struct dls_member {
    uint8_t gateway[DLS_GATEWAY_SIZE];
    uint32_t index;
};

/* By gateway, then by index. */
void dls_group_sort(struct dls_member *members, size_t count);

/* The end of the group that starts at "start": the first member of the next gateway, or count. */
size_t dls_group_end(const struct dls_member *members, size_t count, size_t start);

/* The number of different gateways in a sorted array. */
size_t dls_group_count(const struct dls_member *members, size_t count);

#endif /* DLS_GROUP_H */
