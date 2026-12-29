Related to #

<!-- "Related to", never "Closes", "Fixes" or "Resolves": the issue stays
open until the merged result has been checked (AGENTS.md, How work is
organized). -->

## Changes

-

## For James

-

## Checks

-

## Pages and charts

<!-- Any change to the dashboard, landing page, gallery or a mock-up
(AGENTS.md, Conventions: design and language review). Delete if none. -->

- [ ] Every term defined where it first appears
- [ ] Every ratio, percentage and colour names what it is compared against
- [ ] Every axis titled, with units; ticks say what they mean
- [ ] Legend items read on their own; every number has a unit
- [ ] Shared palette, colour-blind checked; numbers printed where colour matters
- [ ] Rendered and looked at: light, dark, phone width

## New vignette

<!-- Only for a PR that adds a vignette (AGENTS.md, Conventions). Delete if none. -->

- [ ] A complete entry in `vignettes.json` (`check_submission.py` passes)
- [ ] `ex` vignette: baselines blessed on KW61316 and looked at
- [ ] `ex` vignette: `--no-metrics` pass on every active configuration in `Testing/machines.json` (not those in `Testing/retired_configurations.json`), table below
- [ ] In situ vignette (`is`, `gs`): its own check (`is`: CTest test or validate script; `gs`: `run_local.sh` or the in situ suite) passes on every site it names a run command for, table below
- [ ] At least two CodeRabbit reviews, every thread fixed or answered

## Results

<!-- Only for a PR that adds records or a configuration (Testing/ADD_YOUR_SITE.md). Delete if none. -->

- [ ] Every configuration has a complete entry in `Testing/machines.json` (`check_submission.py` passes)
- [ ] The entry's `node_selection` is what the batch script really asks for

## Docs

<!-- AGENTS.md: docs ship with the change, in the same PR. -->

- [ ] Docs updated in this PR (which pages: )
- [ ] Docs not needed, because:
