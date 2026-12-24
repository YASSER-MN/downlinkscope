# Validation of the tool, 24 December 2026

7 runs of 200 confirmed uplinks on the laptop, with the commit in each `.json` file.
`dD-lL`: delay of D ms in each direction, loss of L % in each direction.

- `validation.csv`: result of `bench/validate.py`, one line for each run
- `.tool.csv`: output of the tool, `.gateway.csv`: log of the reference gateway
- `../prediction-e1.csv`: output of `bench/model.py`, from `d0-l0.tool.csv`

To repeat it, with the bench ready (`bench/README.md`), about 20 minutes:

    bench/run.sh validate
    bench/run.sh store results/<time>-validate
