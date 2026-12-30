/*
 * main.c - DownlinkScope command-line entry point: options, signals, rights of root, files,
 * main loop, exit code.
 */
#include "dls/alarm.h"
#include "dls/capture.h"
#include "dls/datagram.h"
#include "dls/display.h"
#include "dls/link.h"
#include "dls/report.h"
#include "dls/semtech.h"
#include "dls/text.h"
#include "dls/tmst.h"
#include "dls/txtime.h"
#include "dls/version.h"

#include <errno.h>
#include <fcntl.h>
#include <getopt.h>
#include <grp.h>
#include <inttypes.h>
#include <linux/capability.h>
#include <pcap/pcap.h>
#include <pwd.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

#define PROGRAM "downlinkscope"
#define NO_MEMORY PROGRAM ": no memory\n"
#define EXIT_USAGE 2

struct options {
    const char *file;
    const char *interface;
    const char *write_file;
    const char *csv_file;
    uint32_t rx1_delay_us;
    int64_t lead_time_us;
    bool summary;
    bool delays;
    bool alarms;
    bool verbose;
    bool help;
    bool version;
};

/* --- Options ------------------------------------------------------------ */

static void print_usage(void)
{
    printf("Usage: downlinkscope -r FILE [-v] [-s] [-d] [-a] [-o FILE] [-R SECONDS] [-m MS]\n"
           "       downlinkscope -i NAME [-w FILE] [-v] [-s] [-d] [-a] [-o FILE] [-R SECONDS]\n"
           "                     [-m MS]\n"
           "Passive measurement of LoRaWAN downlink losses on the\n"
           "Semtech UDP link between a gateway and a network server.\n"
           "\n"
           "  -r, --read FILE       read the packets of a capture file\n"
           "  -i, --interface NAME  capture on this interface, until SIGINT, SIGTERM or SIGHUP\n"
           "  -w, --write FILE      with -i: write the captured packets to this file\n"
           "  -o, --output FILE     write one CSV line for each uplink to this file, at the end\n"
           "  -s, --summary         write the indicators at the end\n"
           "  -d, --delays          write the round trip of the link and the time of the\n"
           "                        server at the end, for each gateway\n"
           "  -a, --alarms          write one line for each repeated frame, for each burst of\n"
           "                        join requests, and for each transmit time of a gateway\n"
           "                        above the legal limit\n"
           "  -R, --rx1-delay SECONDS\n"
           "                        delay of the window RX1, 1 to 15 (default 1), one value\n"
           "                        for all the devices\n"
           "  -m, --lead-time MS    time that the gateway needs before a transmission,\n"
           "                        0 to 1000, up to 3 decimals (default 42.5)\n"
           "  -v, --verbose         write one line for each decoded packet\n"
           "  -h, --help            show this help and exit\n"
           "  -V, --version         show the version and exit\n");
}

/* false: wrong use, and the reason is on the standard error output. */
static bool check_options(const struct options *options, const char *extra)
{
    if (options->help || options->version) {
        return true;
    }
    if (extra != NULL) {
        fprintf(stderr, PROGRAM ": the argument '%s' is not expected\n", extra);
        return false;
    }
    if ((options->file == NULL) == (options->interface == NULL)) {
        fputs(PROGRAM ": exactly one source is necessary: -r FILE or -i NAME\n", stderr);
        return false;
    }
    if (options->write_file != NULL && options->interface == NULL) {
        fputs(PROGRAM ": -w is only possible with -i\n", stderr);
        return false;
    }
    return true;
}

static bool parse_rx1_delay(const char *text, struct options *options)
{
    const char *at = text;
    uint32_t seconds = 0;
    if (!dls_text_read_digits(&at, 2, &seconds) || *at != '\0' || seconds < 1 || seconds > 15) {
        fprintf(stderr, PROGRAM ": -R needs a whole number from 1 to 15, not '%s'\n", text);
        return false;
    }
    options->rx1_delay_us = seconds * DLS_US_PER_S;
    return true;
}

/* The decimals of a number of milliseconds, as microseconds: ".5" is 500. No decimals: 0. */
static bool parse_decimals(const char *at, uint32_t *value_us)
{
    *value_us = 0;
    if (*at == '\0') {
        return true;
    }
    const char *start = at + 1;
    const char *end = start;
    if (*at != '.' || !dls_text_read_digits(&end, 3, value_us) || *end != '\0') {
        return false;
    }
    for (ptrdiff_t digits = end - start; digits < 3; digits++) {
        *value_us *= 10;
    }
    return true;
}

/* Without "double": 42.5 is exactly 42500 us. */
static bool parse_lead_time(const char *text, struct options *options)
{
    const char *at = text;
    uint32_t whole_ms = 0;
    uint32_t part_us = 0;
    if (!dls_text_read_digits(&at, 4, &whole_ms) || !parse_decimals(at, &part_us) ||
        whole_ms * 1000 + part_us > 1000000) {
        fprintf(stderr,
                PROGRAM ": -m needs a number from 0 to 1000 with up to 3 decimals, not '%s'\n",
                text);
        return false;
    }
    options->lead_time_us = whole_ms * 1000 + part_us;
    return true;
}

/* false: the option is wrong, and the reason is on the standard error output. */
static bool set_option(struct options *options, int option)
{
    switch (option) {
    case 'r':
        options->file = optarg;
        return true;
    case 'i':
        options->interface = optarg;
        return true;
    case 'w':
        options->write_file = optarg;
        return true;
    case 'o':
        options->csv_file = optarg;
        return true;
    case 'R':
        return parse_rx1_delay(optarg, options);
    case 'm':
        return parse_lead_time(optarg, options);
    case 's':
        options->summary = true;
        return true;
    case 'd':
        options->delays = true;
        return true;
    case 'a':
        options->alarms = true;
        return true;
    case 'v':
        options->verbose = true;
        return true;
    case 'h':
        options->help = true;
        return true;
    case 'V':
        options->version = true;
        return true;
    default: /* getopt_long() wrote the reason */
        return false;
    }
}

static bool parse_options(int argc, char **argv, struct options *options)
{
    static const struct option names[] = {{"read", required_argument, NULL, 'r'},
                                          {"interface", required_argument, NULL, 'i'},
                                          {"write", required_argument, NULL, 'w'},
                                          {"output", required_argument, NULL, 'o'},
                                          {"rx1-delay", required_argument, NULL, 'R'},
                                          {"lead-time", required_argument, NULL, 'm'},
                                          {"summary", no_argument, NULL, 's'},
                                          {"delays", no_argument, NULL, 'd'},
                                          {"alarms", no_argument, NULL, 'a'},
                                          {"verbose", no_argument, NULL, 'v'},
                                          {"help", no_argument, NULL, 'h'},
                                          {"version", no_argument, NULL, 'V'},
                                          {NULL, 0, NULL, 0}};
    int option = 0;
    while ((option = getopt_long(argc, argv, "r:i:w:o:R:m:sdavhV", names, NULL)) != -1) {
        if (!set_option(options, option)) {
            return false;
        }
    }
    return check_options(options, optind < argc ? argv[optind] : NULL);
}

/* --- Signals ------------------------------------------------------------ */

static struct dls_capture *_Atomic stop_target; /* written before the handler is installed */

static void on_stop_signal(int number)
{
    (void)number;
    int saved = errno;
    dls_capture_stop(atomic_load(&stop_target));
    errno = saved;
}

static bool is_ignored(int number)
{
    struct sigaction action;
    return sigaction(number, NULL, &action) == 0 && action.sa_handler == SIG_IGN;
}

/*
 * SA_RESTART: without it, a signal during a write to a slow output makes the
 * write fail, and stdio loses the lines. In a live capture, libpcap waits in
 * poll(), which returns after a signal with SA_RESTART too. Limit: with -r on a
 * pipe that gives no data, the stop comes only with the next data.
 * A signal that was ignored gets the handler too: a shell ignores SIGINT for a
 * program that it starts with "&". SIGHUP is different: nohup ignores it, so that the
 * program works after the end of the terminal. Without nohup, the end of the terminal
 * is a stop as the others: the results are written.
 */
static void set_stop_handler(void (*handler)(int))
{
    struct sigaction action = {.sa_handler = handler, .sa_flags = SA_RESTART};
    sigemptyset(&action.sa_mask);
    sigaction(SIGINT, &action, NULL);
    sigaction(SIGTERM, &action, NULL);
    if (!is_ignored(SIGHUP)) {
        sigaction(SIGHUP, &action, NULL);
    }
}

/* --- Rights of root ----------------------------------------------------- */

/* The number of a user or a group in a variable of sudo. The largest number is not one: -1. */
static bool read_id(const char *name, uint32_t *id)
{
    const char *text = getenv(name);
    uint64_t value = 0;
    size_t digits = 0;
    while (text != NULL && digits < 10 && text[digits] >= '0' && text[digits] <= '9') {
        value = value * 10 + (uint64_t)(text[digits] - '0');
        digits++;
    }
    *id = (uint32_t)value;
    return digits > 0 && text[digits] == '\0' && value < UINT32_MAX;
}

/* "sudo setcap cap_net_raw+ep PROGRAM" gives a right to a normal user. It is not necessary now. */
static bool drop_capabilities(void)
{
    struct __user_cap_header_struct header = {.version = _LINUX_CAPABILITY_VERSION_3};
    struct __user_cap_data_struct sets[_LINUX_CAPABILITY_U32S_3] = {0};
    if (syscall(SYS_capget, &header, sets) == 0 && (sets[0].permitted | sets[1].permitted) == 0) {
        return true; /* the usual case: this user has no special right */
    }
    memset(sets, 0, sizeof sets);
    return syscall(SYS_capset, &header, sets) == 0;
}

/* With all the groups of the user: the files of a group stay possible. No name: only one group. */
static bool become_user(uint32_t user, uint32_t group)
{
    const struct passwd *entry = getpwuid(user);
    bool grouped = entry != NULL ? initgroups(entry->pw_name, group) == 0 : setgroups(0, NULL) == 0;
    return grouped && setgid(group) == 0 && setuid(user) == 0;
}

/*
 * The source is open: from here the program needs no special right. So with sudo, the user who
 * typed the command reads the packets of the network, and the new files belong to this user.
 * In a shell of root there is no such user, and nothing changes. A value of sudo that is not a
 * number is an error: the program must not stay root without a word. If the file of the program
 * is set-user-ID root, a normal user started it, and the variables of sudo do not count.
 */
static bool give_up_rights(void)
{
    uint32_t user = 0;
    uint32_t group = 0;
    const char *reason = NULL;
    if (geteuid() != 0) {
        reason = drop_capabilities() ? NULL : strerror(errno);
    } else if (getuid() != 0) {
        reason = become_user(getuid(), getgid()) ? NULL : strerror(errno);
    } else if (getenv("SUDO_UID") == NULL) {
        return true;
    } else if (!read_id("SUDO_UID", &user) || (user != 0 && !read_id("SUDO_GID", &group))) {
        reason = "SUDO_UID or SUDO_GID is wrong";
    } else if (user != 0 && !become_user(user, group)) {
        reason = strerror(errno);
    }
    if (reason != NULL) {
        fprintf(stderr, PROGRAM ": cannot give up the rights of root: %s\n", reason);
    }
    return reason == NULL;
}

/* --- Packets ------------------------------------------------------------ */

/* fflush() can return 0 although an earlier write failed: ferror() is necessary too. */
static bool flush_output(void)
{
    bool flushed = fflush(stdout) == 0;
    if (flushed && ferror(stdout) == 0) {
        return true;
    }
    fputs(PROGRAM ": cannot write the output\n", stderr);
    return false;
}

/* Where the packets go. linker is NULL if no option needs it: it keeps all the uplinks. */
struct outputs {
    struct dls_display display;
    bool shows; /* the display writes something during the reading: -v or -a */
    struct dls_linker *linker;
};

/* false: no memory, or a list of the linker is full. */
static bool use_packet(struct outputs *outputs, enum dls_link link,
                       const struct dls_captured *packet)
{
    static struct dls_semtech_msg msg; /* about 70 kilobytes: not on the stack */
    struct dls_datagram datagram;
    enum dls_datagram_status status =
        dls_datagram_decode(link, packet->bytes, packet->captured, packet->wire, &datagram);
    enum dls_semtech_status decoded = DLS_SEMTECH_OK;
    if (status != DLS_DATAGRAM_OK) {
        dls_display_bad_frame(&outputs->display, packet->time_us, status, packet->captured);
    } else {
        decoded = dls_semtech_decode(datagram.content, datagram.content_len, &msg);
        if (decoded == DLS_SEMTECH_NO_MEMORY) {
            return false;
        }
        dls_display_message(&outputs->display, packet->time_us, &datagram, decoded, &msg);
    }
    if (outputs->linker == NULL) {
        return true;
    }
    if (status != DLS_DATAGRAM_OK || decoded != DLS_SEMTECH_OK) {
        dls_linker_datagram(outputs->linker, packet->time_us);
        return true;
    }
    return dls_linker_message(outputs->linker, packet->time_us, &datagram, &msg);
}

/* Why do the results end? The reports then have only the packets before. */
static void write_linker_error(const struct dls_linker *linker)
{
    if (linker != NULL && dls_linker_is_full(linker)) {
        fprintf(stderr,
                PROGRAM ": %u uplinks, orders, PUSH_DATA or reports are the maximum: the results "
                        "end here\n",
                DLS_MAX_ELEMENTS);
    } else {
        fputs(NO_MEMORY, stderr);
    }
}

/*
 * Read until the end, a stop signal or an error. false: the source or the memory failed, or a
 * signal stopped the reading of a file. A full linker ends the results, but not -v and the
 * alarms of -a, which need no list: who sends many messages must not stop them. If there is no
 * memory for one message, without a linker, nothing more is possible.
 */
static bool read_packets(struct dls_capture *capture, struct outputs *outputs)
{
    enum dls_capture_status status = DLS_CAPTURE_PACKET;
    bool linked = true;
    bool goes_on = true;
    while (status == DLS_CAPTURE_PACKET && goes_on && ferror(stdout) == 0) {
        struct dls_captured packet;
        status = dls_capture_next(capture, &packet);
        if (status == DLS_CAPTURE_PACKET &&
            !use_packet(outputs, dls_capture_link(capture), &packet)) {
            write_linker_error(outputs->linker);
            goes_on = outputs->linker != NULL && outputs->shows;
            outputs->linker = NULL;
            linked = false;
        }
    }
    if (status == DLS_CAPTURE_ERROR) {
        fprintf(stderr, PROGRAM ": %s\n", dls_capture_error(capture));
    }
    if (status == DLS_CAPTURE_STOPPED) {
        fputs(PROGRAM ": a signal came before the end of the file: the results end here\n", stderr);
    }
    return linked && status != DLS_CAPTURE_ERROR && status != DLS_CAPTURE_STOPPED;
}

/* --- Files -------------------------------------------------------------- */

/* The two are one file on a disk. Two times the same device or pipe is correct. */
static bool same_file(const struct stat *a, const struct stat *b)
{
    return S_ISREG(a->st_mode) && a->st_dev == b->st_dev && a->st_ino == b->st_ino;
}

/* The standard output must not be the file of -o or -w too: they would overwrite each other. */
static bool is_not_output(const char *path)
{
    struct stat file;
    struct stat output;
    if (stat(path, &file) != 0 || fstat(STDOUT_FILENO, &output) != 0 ||
        !same_file(&file, &output)) {
        return true;
    }
    fprintf(stderr, PROGRAM ": %s is also the standard output\n", path);
    return false;
}

/* The file of -o must not be the source, the file of -w or the standard output. */
static bool csv_file_is_free(const struct options *options)
{
    struct stat csv;
    struct stat other;
    if (stat(options->csv_file, &csv) != 0) {
        return true; /* it does not exist, or open() gives the reason */
    }
    if (!is_not_output(options->csv_file)) {
        return false;
    }
    const char *others[] = {options->file, options->write_file};
    for (size_t i = 0; i < sizeof others / sizeof others[0]; i++) {
        if (others[i] != NULL && stat(others[i], &other) == 0 && same_file(&csv, &other)) {
            fprintf(stderr, PROGRAM ": %s and %s are the same file\n", options->csv_file,
                    others[i]);
            return false;
        }
    }
    return true;
}

/* An older file keeps its content: see empty_csv(). NULL: the reason is on the error output. */
static FILE *open_csv(const struct options *options)
{
    if (!csv_file_is_free(options)) {
        return NULL;
    }
    int descriptor = open(options->csv_file, O_WRONLY | O_CREAT | O_CLOEXEC, 0666);
    FILE *file = descriptor >= 0 ? fdopen(descriptor, "w") : NULL;
    if (file == NULL) {
        fprintf(stderr, PROGRAM ": %s: %s\n", options->csv_file, strerror(errno));
        if (descriptor >= 0) {
            close(descriptor);
        }
        return NULL;
    }
    /* Again: if none of the two files existed, two paths to one file are visible only now. */
    if (!csv_file_is_free(options)) {
        fclose(file);
        return NULL;
    }
    return file;
}

/*
 * Only when all the files are open: a wrong option must not destroy an older result. A pipe
 * and a device have nothing to remove.
 */
static bool empty_csv(FILE *file, const char *path)
{
    struct stat status;
    int descriptor = fileno(file);
    if (fstat(descriptor, &status) == 0 &&
        (!S_ISREG(status.st_mode) || ftruncate(descriptor, 0) == 0)) {
        return true;
    }
    fprintf(stderr, PROGRAM ": %s: %s\n", path, strerror(errno));
    return false;
}

/* fclose() too can fail: it writes the last bytes. */
static bool close_csv(FILE *file, const char *path)
{
    bool written = ferror(file) == 0;
    if (fclose(file) == 0 && written) {
        return true;
    }
    fprintf(stderr, PROGRAM ": cannot write %s\n", path);
    return false;
}

/* The last alarms, the indicators and the delays. false: no memory. */
static bool write_texts(const struct dls_linker *linker, const struct options *options,
                        const struct dls_display *display)
{
    struct dls_txtime txtime = {0};
    if (options->alarms) {
        if (!dls_txtime_calculate(linker, &txtime)) {
            return false;
        }
        dls_display_tx_time(display, &txtime);
    }
    bool success = !options->summary || dls_report_summary(linker, stdout);
    if (success && options->summary && options->alarms) {
        dls_report_alarms(display->alarms, &txtime, stdout);
    }
    dls_txtime_free(&txtime);
    return success && (!options->delays || dls_report_delays(linker, options->summary, stdout));
}

/* Write the CSV file (csv can be NULL), then the texts. */
static bool write_reports(struct dls_linker *linker, const struct options *options,
                          const struct dls_display *display, FILE *csv)
{
    bool success = dls_linker_finish(linker);
    if (success && csv != NULL) {
        dls_report_csv(linker, csv);
    }
    success = success && write_texts(linker, options, display);
    if (!success) {
        fputs(NO_MEMORY, stderr);
    }
    return success;
}

/* The file of -w, then the older content of the file of -o. false: see the error output. */
static bool open_results(const struct options *options, struct dls_capture *capture, FILE *csv)
{
    if (options->write_file != NULL) {
        if (!is_not_output(options->write_file)) {
            return false;
        }
        if (!dls_capture_write_to(capture, options->write_file)) {
            fprintf(stderr, PROGRAM ": %s: %s\n", options->write_file, dls_capture_error(capture));
            return false;
        }
    }
    return csv == NULL || empty_csv(csv, options->csv_file);
}

/*
 * Open the source, and give up the rights that only this step needs. Then open the file of -o
 * and the file of -w: a wrong option must not empty the file of another one. NULL: the reason
 * is on the standard error output.
 */
static struct dls_capture *open_all(const struct options *options, FILE **csv)
{
    char error[DLS_CAPTURE_ERROR_TEXT] = "";
    struct dls_capture *capture = options->file != NULL
                                      ? dls_capture_open_file(options->file, error)
                                      : dls_capture_open_live(options->interface, error);
    if (error[0] != '\0') { /* an error, or a warning of a capture that works */
        fprintf(stderr, PROGRAM ": %s\n", error);
    }
    if (capture == NULL) {
        return NULL;
    }
    bool success = give_up_rights();
    if (success && options->csv_file != NULL) {
        *csv = open_csv(options);
        success = *csv != NULL;
    }
    if (success && open_results(options, capture, *csv)) {
        return capture;
    }
    if (*csv != NULL) {
        fclose(*csv);
    }
    dls_capture_close(capture);
    return NULL;
}

/*
 * Orders come 5 s after an uplink, and R is 1 s: the classes are wrong, and nothing else shows it.
 * If all of them come R + 1 s after it, R is one second too short, or RX1 is not in use.
 */
static void check_rx1_delay(const struct dls_linker *linker)
{
    struct dls_lead lead = dls_linker_other_lead(linker);
    uint32_t delay_s = linker->rx1_delay_us / DLS_US_PER_S;
    if (lead.orders > 0) {
        fprintf(stderr,
                PROGRAM ": %" PRIu64
                        " orders come %u s after an uplink of their device, and R is %" PRIu32
                        " s: check -R%s\n",
                lead.orders, lead.seconds, delay_s,
                lead.seconds == delay_s + 1 ? ", or the server uses only RX2" : "");
    }
}

/* alarms: ready if there is the option -a. */
static int run(const struct options *options, struct dls_alarms *alarms)
{
    FILE *csv = NULL;
    struct dls_capture *capture = open_all(options, &csv);
    if (capture == NULL) {
        return EXIT_FAILURE;
    }
    atomic_store(&stop_target, capture);
    set_stop_handler(on_stop_signal);
    if (options->interface != NULL) {
        setvbuf(stdout, NULL, _IOLBF,
                BUFSIZ); /* also in a pipe, an alarm must be visible at once */
    }

    struct dls_linker linker = {.lead_time_us = options->lead_time_us,
                                .rx1_delay_us = options->rx1_delay_us};
    bool needs_linker = csv != NULL || options->summary || options->delays || options->alarms;
    struct outputs outputs = {.display = {.out = options->verbose ? stdout : NULL,
                                          .alarms = options->alarms ? alarms : NULL,
                                          .alarm_out = stdout},
                              .shows = options->verbose || options->alarms,
                              .linker = needs_linker ? &linker : NULL};
    bool success = read_packets(capture, &outputs);
    uint64_t dropped = 0;
    bool has_dropped = dls_capture_dropped(capture, &dropped);

    /* The handler must not use the capture after its end, and a second Ctrl-C must not cut the
     * results. */
    set_stop_handler(SIG_IGN);
    if (!dls_capture_close(capture)) {
        fprintf(stderr, PROGRAM ": cannot write %s\n", options->write_file);
        success = false;
    }
    if (needs_linker) {
        success = write_reports(&linker, options, &outputs.display, csv) && success;
        check_rx1_delay(&linker);
        dls_linker_free(&linker);
    }
    if (csv != NULL) {
        success = close_csv(csv, options->csv_file) && success;
    }
    success = flush_output() && success;
    if (needs_linker && dropped > 0) {
        fprintf(stderr, PROGRAM ": %" PRIu64 " packets are missing: some classes can be wrong\n",
                dropped);
    }
    dls_display_last_line(&outputs.display, has_dropped ? &dropped : NULL, stderr);
    return success ? EXIT_SUCCESS : EXIT_FAILURE;
}

/*
 * If the caller closed one of the descriptors 0 to 2, the packet socket gets its
 * number, and the text of the program goes out on the network. So fill them. The
 * mode is "read only": a write fails, as with a closed output.
 */
static bool fill_standard_descriptors(void)
{
    int descriptor = 0;
    do {
        descriptor = open("/dev/null", O_RDONLY | O_CLOEXEC);
    } while (descriptor >= 0 && descriptor <= STDERR_FILENO);
    return descriptor >= 0 && close(descriptor) == 0;
}

int main(int argc, char **argv)
{
    if (!fill_standard_descriptors()) {
        return EXIT_FAILURE;
    }
    static char name[] = PROGRAM; /* getopt_long() writes it before its errors */
    struct options options = {.rx1_delay_us = DLS_US_PER_S, .lead_time_us = 42500};
    if (argc > 0) {
        argv[0] = name;
    }
    if (!parse_options(argc, argv, &options)) {
        return EXIT_USAGE;
    }
    signal(SIGPIPE, SIG_IGN); /* a closed pipe is a failed output, see flush_output() */
    if (options.help) {
        print_usage();
        return flush_output() ? EXIT_SUCCESS : EXIT_FAILURE;
    }
    if (options.version) {
        printf(PROGRAM " %s (%s)\n", DLS_VERSION, pcap_lib_version());
        return flush_output() ? EXIT_SUCCESS : EXIT_FAILURE;
    }
    struct dls_alarms alarms = {0};
    if (options.alarms && !dls_alarms_init(&alarms)) {
        fputs(NO_MEMORY, stderr);
        return EXIT_FAILURE;
    }
    int code = run(&options, &alarms);
    dls_alarms_free(&alarms);
    return code;
}
