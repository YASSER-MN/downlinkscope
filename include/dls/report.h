/*
 * report.h - the CSV file (option -o) and the indicators (option -s).
 *
 * The texts are defined in docs/spec/SPEC.md, sections 10 and 11. The functions
 * read a linker after dls_linker_finish(), and write to the FILE of the caller.
 * The caller must check it for write errors.
 */
#ifndef DLS_REPORT_H
#define DLS_REPORT_H

#include "dls/link.h"

#include <stdbool.h>
#include <stdio.h>

/* One line with the names of the columns, then one line for each uplink. */
void dls_report_csv(const struct dls_linker *linker, FILE *out);

/* false: no memory, and nothing was written. */
bool dls_report_summary(const struct dls_linker *linker, FILE *out);

#endif /* DLS_REPORT_H */
