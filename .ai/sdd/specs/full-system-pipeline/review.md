# MET-138 agent verification

Human review/approval: pending. Human intervention and measured effort: unknown.

The pipeline already built, tested and deployed most of the system. This change closes the gaps found in
design.md: the architecture guards now run in CI (`architecture` job), image build and dev deployment now wait for
every quality and test job, one `Full-system pipeline gate (NFR-090)` check reports the overall result, and
`deploy-dev` runs only after that gate passes. 26 new guard tests (with negative controls) failed 6 times on the old
workflow and pass on the new one; all 50 architecture tests pass.

Not yet observed: the GitHub Actions run, image builds and the dev deployment with the new job graph.
Open: lockfiles for four components (reproducibility), branch protection, simulators not deployed.
See [the report](../../../docs/testing/nfr-090-full-system-pipeline.md). No application code, schema or contract changed.
