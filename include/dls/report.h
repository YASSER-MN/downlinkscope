/*
 * report.h - the CSV file (option -o), the indicators (option -s, with -a too) and the
 * delays (option -d).
 *
 * The texts are defined in docs/spec/SPEC.md, sections 10 to 13. The functions
 * read a linker after dls_linker_finish(), and write to the FILE of the caller.
 * The caller must check it for write errors.
 */
#ifndef DLS_REPORT_H
#define DLS_REPORT_H

#include "dls/alarm.h"
#include "dls/link.h"
#include "dls/txtime.h"

#include <stdbool.h>
#include <stdio.h>

/* One line with the names of the columns, then one line for each uplink. */
void dls_report_csv(const struct dls_linker *linker, FILE *out);

/* false: no memory, and nothing was written. */
bool dls_report_summary(const struct dls_linker *linker, FILE *out);

/* The last lines of the indicators, with the option -a. An empty line comes first. */
void dls_report_alarms(const struct dls_alarms *alarms, const struct dls_txtime *txtime, FILE *out);

/*
 * The round trip and the time of the server, one block for each gateway. After the
 * text of -s, an empty line comes first. false: no memory, and nothing was written.
 */
bool dls_report_delays(const struct dls_linker *linker, bool after_summary, FILE *out);

#endif /* DLS_REPORT_H */
