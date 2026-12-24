/*
 * main.c - DownlinkScope command-line entry point: options, signals, main loop,
 * exit code.
 */
#include "dls/capture.h"
#include "dls/datagram.h"
#include "dls/display.h"
#include "dls/semtech.h"
#include "dls/version.h"

#include <errno.h>
#include <fcntl.h>
#include <getopt.h>
#include <pcap/pcap.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#define PROGRAM "downlinkscope"
#define EXIT_USAGE 2

struct options {
    const char *file;
    const char *interface;
    const char *write_file;
    bool verbose;
    bool help;
    bool version;
};

/* --- Options ------------------------------------------------------------ */

static void print_usage(void)
{
    printf("Usage: downlinkscope -r FILE [-v]\n"
           "       downlinkscope -i NAME [-w FILE] [-v]\n"
           "Passive measurement of LoRaWAN downlink losses on the\n"
           "Semtech UDP link between a gateway and a network server.\n"
           "\n"
           "  -r, --read FILE       read the packets of a capture file\n"
           "  -i, --interface NAME  capture on this interface, until SIGINT or SIGTERM\n"
           "  -w, --write FILE      with -i: write the captured packets to this file\n"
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

static bool parse_options(int argc, char **argv, struct options *options)
{
    static const struct option names[] = {{"read", required_argument, NULL, 'r'},
                                          {"interface", required_argument, NULL, 'i'},
                                          {"write", required_argument, NULL, 'w'},
                                          {"verbose", no_argument, NULL, 'v'},
                                          {"help", no_argument, NULL, 'h'},
                                          {"version", no_argument, NULL, 'V'},
                                          {NULL, 0, NULL, 0}};
    int option = 0;
    while ((option = getopt_long(argc, argv, "r:i:w:vhV", names, NULL)) != -1) {
        switch (option) {
        case 'r':
            options->file = optarg;
            break;
        case 'i':
            options->interface = optarg;
            break;
        case 'w':
            options->write_file = optarg;
            break;
        case 'v':
            options->verbose = true;
            break;
        case 'h':
            options->help = true;
            break;
        case 'V':
            options->version = true;
            break;
        default: /* getopt_long() wrote the reason */
            return false;
        }
    }
    return check_options(options, optind < argc ? argv[optind] : NULL);
}

/* --- Signals ------------------------------------------------------------ */

static struct dls_capture *stop_target; /* written before the handler is installed */

static void on_stop_signal(int number)
{
    (void)number;
    int saved = errno;
    dls_capture_stop(stop_target);
    errno = saved;
}

/*
 * SA_RESTART: without it, a signal during a write to a slow output makes the
 * write fail, and stdio loses the lines. In a live capture, libpcap waits in
 * poll(), which returns after a signal with SA_RESTART too. Limit: with -r on a
 * pipe that gives no data, the stop comes only with the next data.
 * A signal that was ignored gets the handler too: a shell ignores SIGINT for a
 * program that it starts with "&".
 */
static void set_stop_handler(void (*handler)(int))
{
    struct sigaction action = {.sa_handler = handler, .sa_flags = SA_RESTART};
    sigemptyset(&action.sa_mask);
    sigaction(SIGINT, &action, NULL);
    sigaction(SIGTERM, &action, NULL);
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

static void show_packet(struct dls_display *display, enum dls_link link,
                        const struct dls_captured *packet)
{
    static struct dls_semtech_msg msg; /* about 70 kilobytes: not on the stack */
    struct dls_datagram datagram;
    enum dls_datagram_status status =
        dls_datagram_decode(link, packet->bytes, packet->captured, packet->wire, &datagram);
    if (status != DLS_DATAGRAM_OK) {
        dls_display_bad_frame(display, packet->time_us, status, packet->captured);
        return;
    }
    enum dls_semtech_status decoded =
        dls_semtech_decode(datagram.content, datagram.content_len, &msg);
    dls_display_message(display, packet->time_us, &datagram, decoded, &msg);
}

/* Read until the end, a stop signal or an error. false: the source or the output failed. */
static bool read_packets(struct dls_capture *capture, struct dls_display *display)
{
    enum dls_capture_status status = DLS_CAPTURE_PACKET;
    while (status == DLS_CAPTURE_PACKET && ferror(stdout) == 0) {
        struct dls_captured packet;
        status = dls_capture_next(capture, &packet);
        if (status == DLS_CAPTURE_PACKET) {
            show_packet(display, dls_capture_link(capture), &packet);
        }
    }
    bool written = flush_output();
    if (status == DLS_CAPTURE_ERROR) {
        fprintf(stderr, PROGRAM ": %s\n", dls_capture_error(capture));
    }
    return written && status != DLS_CAPTURE_ERROR;
}

/* Open the source, and the file of -w. NULL: the reason is on the standard error output. */
static struct dls_capture *open_source(const struct options *options)
{
    char error[DLS_CAPTURE_ERROR_TEXT] = "";
    struct dls_capture *capture = options->file != NULL
                                      ? dls_capture_open_file(options->file, error)
                                      : dls_capture_open_live(options->interface, error);
    if (error[0] != '\0') { /* an error, or a warning of a capture that works */
        fprintf(stderr, PROGRAM ": %s\n", error);
    }
    if (capture != NULL && options->write_file != NULL &&
        !dls_capture_write_to(capture, options->write_file)) {
        fprintf(stderr, PROGRAM ": %s: %s\n", options->write_file, dls_capture_error(capture));
        dls_capture_close(capture);
        return NULL;
    }
    return capture;
}

static int run(const struct options *options)
{
    struct dls_capture *capture = open_source(options);
    if (capture == NULL) {
        return EXIT_FAILURE;
    }
    stop_target = capture;
    set_stop_handler(on_stop_signal);

    struct dls_display display = {.out = options->verbose ? stdout : NULL};
    bool success = read_packets(capture, &display);
    uint64_t dropped = 0;
    bool has_dropped = dls_capture_dropped(capture, &dropped);

    set_stop_handler(SIG_IGN); /* the handler must not use the capture after its end */
    if (!dls_capture_close(capture)) {
        fprintf(stderr, PROGRAM ": cannot write %s\n", options->write_file);
        success = false;
    }
    dls_display_last_line(&display, has_dropped ? &dropped : NULL, stderr);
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
    struct options options = {0};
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
    return run(&options);
}
