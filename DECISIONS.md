# Decisions

1. Use the standard library and Linux command-line interfaces. Deploy via a clone and the executable entry point.
2. Treat PCI enumeration as the prerequisite for NVIDIA package or module changes. Use per-address ancestry and verified operator mapping to explain errors.
3. Keep current and previous boot messages distinct. A previous failure can guide comparison without becoming a current diagnosis.
4. Restrict repair to one action per invocation and compare live post-action evidence. Journal starts before the first system change.
5. Simulate and review package changes, reject unrelated removals and downgrades, and retain package versions and the current boot context for manual recovery.
6. Export allowlisted fields. Free text can contain arbitrarily formatted identifiers and remains in the private report.
7. Separate guided driver jobs from targeted repairs. A job approves exact driver versions and recomputes dependencies between boots. Only approved driver changes and purge can remove recognized driver packages.
8. Require fresh boot evidence after a package change. Leave the last driver installed and allow explicit recovery. Avoid automatic rollback when an older package may be unavailable.
9. Keep automatic rebooting confined to an opt-in lab installation. Expose JSON and reboot-required status for external provisioning systems.
