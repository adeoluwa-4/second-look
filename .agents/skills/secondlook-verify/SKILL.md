---
name: secondlook-verify
description: Use when reviewing a SecondLook diff for defects or verifying a SecondLook change before reporting completion or readiness.
license: MIT
---

# Verify SecondLook changes

Adapted from Superpowers verification-before-completion. See [license](LICENSE.txt) and [provenance](../README.md#public-sources).

1. Read the request, relevant design decisions, and diff. For reviews, inspect changed callers, saved data, error handling, privacy, resource bounds, and missing regression coverage. Report concrete defects first with file, line, and user impact. Distinguish findings from questions about open design decisions.
2. Choose fresh checks that prove the requested outcome through its normal entry point. Inspect the checkout for available commands. A docs-only change needs content, reference and diff checks. A behavior change needs evidence for the affected behavior and relevant regressions.
3. Run the checks and read their full output and exit status. Use synthetic or seeded data and existing mocks for routine integration. For live claims, label mock, local, phone, and hosted results separately. A seeded lookup does not prove real camera capture, and a successful bundle does not prove on-device speech.
4. Report what ran, what passed, and what remains unverified. Check the staged or final diff for unrelated files, credentials and media. A failing or unavailable check remains a finding. A passing check from earlier work does not verify the current diff.

This skill verifies work. Publishing, recording with live media, deploying, and spending hosted credits require explicit user authorization.
