# DownlinkScope build file.
# Targets: all, test, asan, coverage, fuzz, lint, format, compdb, verify-fast, verify, bench-lib,
# predictions, reproduce, data-sums, check-data, bench-up, bench-down, clean, help.

CC      ?= cc
BUILD   := build
TARGET  := $(BUILD)/downlinkscope

PCAP_CFLAGS := $(shell pkg-config --cflags libpcap)
PCAP_LIBS   := $(shell pkg-config --libs libpcap)

WARN    := -Wall -Wextra -Wpedantic -Wshadow -Wconversion -Wsign-conversion \
           -Wformat=2 -Wstrict-prototypes -Wmissing-prototypes -Werror
HARDEN  := -D_FORTIFY_SOURCE=2 -fstack-protector-strong
CSTD    := -std=c11 -D_DEFAULT_SOURCE
CPPFLAGS += -Iinclude
# OPT holds optimisation and instrumentation flags. The sanitizer build
# overrides only OPT, so the standard and warning flags always stay active.
OPT     ?= -O2
CFLAGS  ?=
ALL_CFLAGS := $(OPT) $(CSTD) $(WARN) $(PCAP_CFLAGS) $(CFLAGS)

SAN     := -O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer -fno-sanitize-recover=all

# Library sources: everything in src/ except the program entry point.
LIB_SRC := $(filter-out src/main.c,$(wildcard src/*.c))
LIB_OBJ := $(LIB_SRC:src/%.c=$(BUILD)/obj/%.o)

TEST_SRC := $(wildcard tests/unit/test_*.c)
TEST_BIN := $(TEST_SRC:tests/unit/%.c=$(BUILD)/tests/%)

# The same program with at most 256 elements in each list: tests/cli.sh fills one of them.
SHORT     := $(BUILD)/tests/downlinkscope
SHORT_OBJ := $(BUILD)/obj/short-main.o $(BUILD)/obj/short-link.o

UNITY_DIR := third_party/unity
UNITY_OBJ := $(BUILD)/obj/unity.o
# Third-party code: warnings shown, but never treated as errors.
UNITY_CFLAGS := $(CSTD) -O1 -g -Wall

# The JSON parser reads data from the network, so it gets the protection of HARDEN and the
# instrumentation of OPT (sanitizers) too. A Semtech message has a nesting depth of 3.
CJSON_DIR := third_party/cjson
CJSON_OBJ := $(BUILD)/obj/cJSON.o
CJSON_DEF := -DCJSON_NESTING_LIMIT=16

# Fuzzer: libFuzzer is a part of clang, so this target does not use CC.
FUZZ_CC   ?= clang
FUZZ_TIME ?= 60
FUZZ_DIR  := $(BUILD)/fuzz
FUZZ_SAN  := -O1 -g -fsanitize=fuzzer,address,undefined -fno-omit-frame-pointer \
             -fno-sanitize-recover=all

# The queue of the Semtech gateway, for the simulated gateway of the bench
# (bench/semtech_queue.py). The files of Semtech are compiled without a change, and
# their warnings are not errors. The program downlinkscope does not contain them.
# One folder for all the builds: Python cannot load a library with sanitizers.
SEMTECH_DIR := third_party/semtech
GATEWAY_LIB := build/libgateway.so
GATEWAY_OBJ := $(addprefix build/obj/gateway-,queue.o jitqueue.o loragw_aux.o)
GATEWAY_FLAGS := -O2 -fPIC -Ibench/gateway -isystem $(SEMTECH_DIR)

LINT_SRC := $(wildcard src/*.c include/dls/*.h tests/unit/*.c tests/fuzz/*.c)
GATEWAY_LINT := $(wildcard bench/gateway/*.[ch])

.PHONY: all test asan coverage fuzz lint format compdb verify-fast verify bench-lib predictions reproduce \
        data-sums check-data bench-up bench-down clean help

all: $(TARGET)

$(TARGET): $(BUILD)/obj/main.o $(LIB_OBJ) $(CJSON_OBJ)
	$(CC) $(ALL_CFLAGS) $(LDFLAGS) -o $@ $^ $(PCAP_LIBS)

# The compiler writes no dependency on a file of -isystem.
$(BUILD)/obj/semtech.o: $(CJSON_DIR)/cJSON.h

$(BUILD)/obj/%.o: src/%.c | $(BUILD)/obj
	$(CC) $(CPPFLAGS) -isystem $(CJSON_DIR) $(HARDEN) $(ALL_CFLAGS) -MMD -MP -c -o $@ $<

$(BUILD)/obj/short-%.o: src/%.c | $(BUILD)/obj
	$(CC) $(CPPFLAGS) -DDLS_MAX_ELEMENTS=256 -isystem $(CJSON_DIR) $(HARDEN) $(ALL_CFLAGS) -MMD -MP -c -o $@ $<

$(SHORT): $(SHORT_OBJ) $(filter-out %/link.o,$(LIB_OBJ)) $(CJSON_OBJ) | $(BUILD)/tests
	$(CC) $(ALL_CFLAGS) $(LDFLAGS) -o $@ $^ $(PCAP_LIBS)

$(UNITY_OBJ): $(UNITY_DIR)/unity.c | $(BUILD)/obj
	$(CC) $(UNITY_CFLAGS) -c -o $@ $<

$(CJSON_OBJ): $(CJSON_DIR)/cJSON.c $(CJSON_DIR)/cJSON.h | $(BUILD)/obj
	$(CC) $(HARDEN) $(OPT) $(CSTD) -Wall $(CJSON_DEF) -c -o $@ $<

$(BUILD)/tests/test_%: tests/unit/test_%.c $(LIB_OBJ) $(UNITY_OBJ) $(CJSON_OBJ) | $(BUILD)/tests
	$(CC) $(CPPFLAGS) -I$(UNITY_DIR) $(ALL_CFLAGS) $(LDFLAGS) -o $@ $^ $(PCAP_LIBS)

build/obj/gateway-queue.o: bench/gateway/queue.c $(wildcard bench/gateway/*.h $(SEMTECH_DIR)/*.h)
	mkdir -p $(@D)
	$(CC) $(GATEWAY_FLAGS) $(CSTD) $(WARN) -c -o $@ $<

build/obj/gateway-%.o: $(SEMTECH_DIR)/%.c bench/gateway/config.h $(wildcard $(SEMTECH_DIR)/*.h)
	mkdir -p $(@D)
	$(CC) $(GATEWAY_FLAGS) -std=gnu11 -Wall -c -o $@ $<

$(GATEWAY_LIB): $(GATEWAY_OBJ)
	$(CC) -shared -pthread -o $@ $^ -lm

bench-lib: $(GATEWAY_LIB)

# The published predictions of the experiments, again from the measured values of data/e0.
# 'git diff data' must then show nothing.
predictions: $(GATEWAY_LIB)
	bench/predict.sh

# The predictions, the analysis of each stored experiment, then the figures of the report in
# figures/. 'git diff data' must then show nothing. e0 and e0-tts have no prediction: they are their source.
# e18 has other runs (the emulator ELoRa), so its own program makes its table.
# Without the data of a figure: only a message. Needs matplotlib in bench/.venv.
reproduce: predictions
	@set -e; for f in data/*/runs.csv; do n=$$(basename $$(dirname $$f)); \
	  case $$n in e0|e0-tts) continue;; esac; echo "== $$n"; \
	  if [ $$n = e18 ]; then python3 bench/elora/experiment.py --table data/e18; \
	  elif [ $$n = e6 ]; then python3 bench/second_machine.py; python3 bench/causes.py data/e6; \
	  else python3 bench/analyse.py $$n; python3 bench/causes.py data/$$n; \
	    case $$n in e1|e4|e5|e7|e9|e10|e13|e20|e21) python3 bench/secondary.py --experiment $$n;; esac; fi; done
	python3 bench/rhythm.py data/e1
	python3 bench/tts/rule.py
	python3 bench/load.py data/e6/runs --pairs --runs 10 >data/load-pairs.csv
	bench/.venv/bin/python bench/figures.py

# The checksums of all the files of data/. A changed raw result is an error in both targets. 'make lint' does
# the check too, so each verification and the CI have it.
data-sums:
	python3 bench/data_sums.py

check-data:
	python3 bench/data_sums.py --check

# Unit tests, then the Python tools of the bench, then the program of the same
# build from outside. The last lines name the live tests that this computer does not permit.
NOT_TESTED := $(BUILD)/not-tested.txt

test: $(TEST_BIN) $(TARGET) $(SHORT) $(GATEWAY_LIB)
	@for p in python3 jq; do command -v $$p >/dev/null || { echo "make test needs the program $$p"; exit 1; }; done
	@python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || { echo "make test needs Python 3.10 or later"; exit 1; }
	@rm -f $(NOT_TESTED)
	@set -e; for t in $(TEST_BIN); do echo "== $$t"; $$t; done
	DLS_PROGRAM=$(TARGET) python3 tests/bench/test_bench.py
	python3 tests/bench/test_queue.py
	python3 tests/bench/test_analyse.py
	python3 tests/bench/test_elora.py
	python3 tests/bench/test_rule.py
	python3 tests/bench/test_tcp_link.py
	python3 tests/bench/test_clock.py
	DLS_PROGRAM=$(TARGET) python3 tests/bench/test_recheck.py
	DLS_NOT_TESTED=$(NOT_TESTED) bash tests/cli.sh $(TARGET)
	tests/golden/check.sh $(TARGET)
	DLS_NOT_TESTED=$(NOT_TESTED) tests/golden/live.sh $(TARGET)
	@echo "test: PASS"
	@if [ -s $(NOT_TESTED) ]; then echo "test: this computer does not permit these parts, the CI runs them:"; cat $(NOT_TESTED); fi

# Build with AddressSanitizer and UndefinedBehaviorSanitizer, then run the tests.
# A separate folder: objects of the two builds cannot be linked together.
asan:
	$(MAKE) test BUILD=build/asan OPT="$(SAN)" LDFLAGS="-fsanitize=address,undefined" HARDEN=""

# The same tests with the counters of gcov, then a table: lines and branches of each file, and
# the lines that no test reaches. Start from zero: the counters of two runs are added. Needs gcc.
# Some tests of the bench use the normal program too, so it comes first.
coverage: $(TARGET)
	rm -rf build/coverage
	$(MAKE) test BUILD=build/coverage OPT="-O0 -g --coverage" LDFLAGS="--coverage" HARDEN=""
	python3 -B tests/coverage.py build/coverage/obj

# Two targets, FUZZ_TIME seconds for each one: the decoders with one datagram, then
# the linker and the report with a sequence of datagrams. New inputs and findings:
# build/fuzz.
$(FUZZ_DIR)/cJSON.o: $(CJSON_DIR)/cJSON.c $(CJSON_DIR)/cJSON.h | $(FUZZ_DIR)
	$(FUZZ_CC) $(FUZZ_SAN) $(CSTD) -Wall $(CJSON_DEF) -c -o $@ $<

$(FUZZ_DIR)/fuzz_%: tests/fuzz/fuzz_%.c $(LIB_SRC) $(FUZZ_DIR)/cJSON.o $(wildcard include/dls/*.h)
	$(FUZZ_CC) $(CPPFLAGS) -isystem $(CJSON_DIR) $(FUZZ_SAN) $(CSTD) $(WARN) $(PCAP_CFLAGS) \
	  -o $@ $(filter %.c %.o,$^) $(PCAP_LIBS)

fuzz: $(FUZZ_DIR)/fuzz_semtech $(FUZZ_DIR)/fuzz_sequence
	mkdir -p $(FUZZ_DIR)/corpus $(FUZZ_DIR)/corpus_sequence
	python3 tests/fuzz/make_seeds.py tests/fuzz/seeds.txt $(FUZZ_DIR)/seeds
	python3 tests/fuzz/make_seeds.py --sequences tests/fuzz/sequences.txt $(FUZZ_DIR)/seeds_sequence
	$(FUZZ_DIR)/fuzz_semtech -max_total_time=$(FUZZ_TIME) -max_len=65507 -verbosity=0 \
	  -print_final_stats=1 -artifact_prefix=$(FUZZ_DIR)/ $(FUZZ_DIR)/corpus $(FUZZ_DIR)/seeds
	$(FUZZ_DIR)/fuzz_sequence -max_total_time=$(FUZZ_TIME) -max_len=8192 -verbosity=0 \
	  -print_final_stats=1 -artifact_prefix=$(FUZZ_DIR)/ $(FUZZ_DIR)/corpus_sequence \
	  $(FUZZ_DIR)/seeds_sequence

# The tool is passive (requirement T13): no function that sends a packet, in the
# source and in the symbols that the program takes from the libraries. A write to the
# descriptor of the capture sends a packet too, so no function gives this descriptor. The
# symbol pcap_next_ex must be there: an empty list would hide an error of nm. tests/cli.sh
# also counts the frames that leave the interface of a live capture.
SEND_FUNCTIONS := pcap_inject|pcap_sendpacket|pcap_sendqueue_transmit|send|sendto|sendmsg|sendmmsg|sendfile|splice|write|writev|pwrite|pcap_fileno|pcap_file|pcap_get_selectable_fd

# In French, awk writes and reads a decimal comma: each script chooses the language C.
LANGUAGE_SRC := $(wildcard bench/*.sh tests/*.sh tests/golden/*.sh)

lint: $(TARGET) check-data
	@! grep -L '^export LC_ALL=C$$' $(LANGUAGE_SRC) | grep . || { echo "lint: 'export LC_ALL=C' is missing in these scripts"; exit 1; }
	clang-format --dry-run --Werror $(LINT_SRC) $(GATEWAY_LINT)
	cppcheck --quiet --error-exitcode=1 --enable=warning,style,performance,portability \
	  --std=c11 --inline-suppr -Iinclude src include tests/unit tests/fuzz
	clang-tidy --quiet $(filter %.c,$(LINT_SRC)) -- $(CPPFLAGS) -I$(UNITY_DIR) -isystem $(CJSON_DIR) $(CSTD) $(PCAP_CFLAGS)
	shellcheck bench/*.sh tests/*.sh tests/golden/*.sh
	PYTHONPYCACHEPREFIX=$(BUILD)/pycache python3 -m py_compile bench/*.py bench/elora/*.py bench/tts/*.py tests/*.py tests/bench/*.py tests/fuzz/*.py tests/golden/*.py
	! grep -nE '\<($(SEND_FUNCTIONS))[[:space:]]*\(' src/*.c include/dls/*.h
	! grep -n 'syscall(' src/*.c include/dls/*.h | grep -vE 'SYS_cap(get|set),'
	nm -D --undefined-only $(TARGET) >$(BUILD)/symbols.txt
	grep -q 'pcap_next_ex' $(BUILD)/symbols.txt
	! grep -E '[[:space:]]($(SEND_FUNCTIONS))(@|$$)' $(BUILD)/symbols.txt
	@echo "lint: passive program (T13): PASS"

format:
	clang-format -i $(LINT_SRC) $(GATEWAY_LINT)

# Quick gate, for each commit: format check, build with -Werror, unit tests.
verify-fast:
	clang-format --dry-run --Werror $(LINT_SRC) $(GATEWAY_LINT)
	$(MAKE) all test

# Full gate, for each finished step: the quick gate, the lint and the sanitizers.
verify: verify-fast
	$(MAKE) lint
	$(MAKE) asan
	@echo "verify: PASS"

# compile_commands.json for CLion code analysis.
compdb:
	$(MAKE) clean
	bear -- $(MAKE) all $(TEST_BIN)

# Test bench: network namespaces with netem, then ChirpStack in Docker.
# See bench/README.md. The network commands need root rights.
bench-up:
	sudo bench/netns.sh up
	bench/bench.sh up

bench-down:
	-bench/bench.sh down
	sudo bench/netns.sh down

$(BUILD)/obj $(BUILD)/tests $(FUZZ_DIR):
	mkdir -p $@

clean:
	rm -rf $(BUILD)

help:
	@echo "make         build $(TARGET)"
	@echo "make test    unit tests, then tests of the program (files, live capture)"
	@echo "make asan    the same tests with sanitizers"
	@echo "make coverage    the same tests, then the lines and branches that they reach"
	@echo "make fuzz    fuzz the decoders, then the linker, with clang (FUZZ_TIME=60 seconds each)"
	@echo "make lint    clang-format check, cppcheck, clang-tidy, shellcheck, passive program, checksums"
	@echo "make format  format the sources in place"
	@echo "make verify-fast  format check, build and unit tests (each commit)"
	@echo "make verify       verify-fast, lint and sanitizers (each finished step)"
	@echo "make compdb  write compile_commands.json for the IDE"
	@echo "make bench-lib   build the original queue of the gateway for the bench"
	@echo "make predictions  calculate the published predictions again (data/prediction-*.csv)"
	@echo "make reproduce    the predictions, the analysis of data/, and the figures"
	@echo "make data-sums    write the checksums of data/ after a new result"
	@echo "make check-data   compare data/ with its checksums"
	@echo "make bench-up    start the test bench (see bench/README.md)"
	@echo "make bench-down  stop the test bench"

-include $(wildcard $(BUILD)/obj/*.d)
