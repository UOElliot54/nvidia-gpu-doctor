# Decisions

1. Use the standard library and Linux command-line interfaces. Deploy via a clone and the executable entry point.
2. Treat PCI enumeration as the prerequisite for NVIDIA package or module changes. Use per-address ancestry and verified operator mapping to explain errors.
3. Keep current and previous boot messages distinct. A previous failure can guide comparison without becoming a current diagnosis.
4. Restrict repair to one action per invocation and compare live post-action evidence. Journal starts before the first system change.
5. Simulate and review package changes, reject removals and downgrades, and retain package versions and the current boot context for manual recovery.
6. Export allowlisted fields. Free text can contain arbitrarily formatted identifiers and remains in the private report.
