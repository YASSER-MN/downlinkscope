#!/usr/bin/env bash
#
# campaign.sh - measure all the runs of a campaign, or continue it after a stop.
#
# Usage: bash bench/campaign.sh NAME [MAX_RUNS]
#   NAME      a campaign of bench/plan.py, for example e0
#   MAX_RUNS  stop after this number of runs, for a trial
#
# The steps of one run are in run.sh, and the checks are in campaign.py.
# Results: results/NAME/

set -euo pipefail
export LC_ALL=C

exec "$(dirname "${BASH_SOURCE[0]}")/run.sh" campaign "$@"
