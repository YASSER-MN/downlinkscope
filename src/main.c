/*
 * main.c - DownlinkScope command-line entry point: options, main loop, exit code.
 */
#include "dls/capture.h"
#include "dls/datagram.h"
#include "dls/display.h"
#include "dls/semtech.h"
#include "dls/version.h"

#include <getopt.h>
#include <pcap/pcap.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>

#define PROGRAM "downlinkscope"
#define EXIT_USAGE 2

struct options {
    const char *file;
    bool verbose;
    bool help;
    bool version;
};

static void print_usage(void)
{
    printf("Usage: downlinkscope -r FILE [-v]\n"
           "Passive measurement of LoRaWAN downlink losses on the\n"
           "Semtech UDP link between a gateway and a network server.\n"
           "\n"
           "  -r, --read FILE       read the packets of a capture file\n"
           "  -v, --verbose         write one line for each decoded packet\n"
           "  -h, --help            show this help and exit\n"
           "  -V, --version         show the version and exit\n");
}

/* false: wrong use, and the reason is on the standard error output. */
static bool parse_options(int argc, char **argv, struct options *options)
{
    static const struct option names[] = {{"read", required_argument, NULL, 'r'},
                                          {"verbose", no_argument, NULL, 'v'},
                                          {"help", no_argument, NULL, 'h'},
                                          {"version", no_argument, NULL, 'V'},
                                          {NULL, 0, NULL, 0}};
    int option = 0;
    while ((option = getopt_long(argc, argv, "r:vhV", names, NULL)) != -1) {
        switch (option) {
        case 'r':
            options->file = optarg;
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
    if (options->help || options->version) {
        return true;
    }
    if (optind < argc) {
        fprintf(stderr, PROGRAM ": the argument '%s' is not expected\n", argv[optind]);
        return false;
    }
    if (options->file == NULL) {
        fputs(PROGRAM ": a source is necessary: -r FILE\n", stderr);
        return false;
    }
    return true;
}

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

/* Read all the packets, then write the last line. Return the exit code. */
static int read_packets(struct dls_capture *capture, bool verbose)
{
    struct dls_display display = {.out = verbose ? stdout : NULL};
    enum dls_capture_status status = DLS_CAPTURE_PACKET;
    while (status == DLS_CAPTURE_PACKET && ferror(stdout) == 0) {
        struct dls_captured packet;
        status = dls_capture_next(capture, &packet);
        if (status == DLS_CAPTURE_PACKET) {
            show_packet(&display, dls_capture_link(capture), &packet);
        }
    }

    int code = flush_output() ? EXIT_SUCCESS : EXIT_FAILURE;
    if (status == DLS_CAPTURE_ERROR) {
        fprintf(stderr, PROGRAM ": %s\n", dls_capture_error(capture));
        code = EXIT_FAILURE;
    }
    dls_display_last_line(&display, NULL, stderr);
    return code;
}

int main(int argc, char **argv)
{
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

    char error[DLS_CAPTURE_ERROR_TEXT] = "";
    struct dls_capture *capture = dls_capture_open_file(options.file, error);
    if (capture == NULL) {
        fprintf(stderr, PROGRAM ": %s\n", error);
        return EXIT_FAILURE;
    }
    int code = read_packets(capture, options.verbose);
    dls_capture_close(capture);
    return code;
}
