# App Review lessons

**Rejection -> Gate** is mandatory across our iOS apps. A rejection fix is only Done
when the shared [preflight CLI](../tools/ios/asc_preflight.py) checks the failure,
a regression test demonstrates it and this ledger has a one-line entry linking the
lesson to the rule. See [company process](https://github.com/Frazzled-Productions/ops/blob/main/standards/process.md).

| Lesson | Date | App | Guideline | Rejection -> Gate |
| --- | --- | --- | --- | --- |
| 1 | 2026-12-28 | Loop Year 1.1 | 3.1.2 | Missing EULA link in ASC descriptions for en-US, en-CA and en-GB when introducing Loop Year Annual -> `ASC-3.1.2-EULA` |

## Running the gate

Use Python 3.9+ and OpenSSL. Run from a checkout of this repository.

```sh
python3 tools/ios/asc_preflight.py --repo-root ../loop-year --json
python3 tools/ios/asc_preflight.py --app-id 123456789 --version-id VERSION_RESOURCE_ID
python3 -m unittest discover -s tools/ios -p test_asc_preflight.py
```

Combine both modes in one invocation if needed. Exit 0 means pass and 1 means
findings or an incomplete check. JSON contains `passed` and `findings` with
`rule` and `message`. The [workflow example](../README.md#app-store-preflight)
uses the same environment variable names for the team API key, issuer and key ID.
Supply the raw multiline .p8 contents in ASC_PRIVATE_KEY. Keep secrets out of PR jobs.

- **ASC-3.1.2-EULA** checks the newest in-flight version and editable app info by default.
  Without a submission it selects the latest non-removed release. Pass a version
  resource ID to override version selection. Any subscription in any group triggers it, including the first
  subscription awaiting review. Use a separate line for each link, for example
  `Terms of Use: https://www.apple.com/legal/internet-services/itunes/dev/stdeula/`
  and `Privacy Policy: https://example.org/privacy`. Label custom URLs with
  Terms of Use, EULA or Privacy Policy, even in translated copy. A matching
  app info locale's privacyPolicyUrl also works. Probes use HEAD with GET fallback on 403, 405 or 501, follow up to five
  public HTTPS redirects
  and require a final HTTP 200. `--skip-network` skips URL probes in tests only.
  ASC metadata still requires access.
- **ASC-IAP-SCREENSHOT** checks every subscription and IAP in READY_TO_SUBMIT,
  WAITING_FOR_REVIEW or MISSING_METADATA. This includes other pending products
  because the gate uses app-wide inventory.
- **BUNDLE-APPICON-PNG** checks all icons for PNG integrity and transparency.
  Marketing icons must be 1024x1024.
  Non-PNG icon files fail even when their dimensions cannot be established.
- **BUNDLE-PRIVACY-MANIFEST** checks source presence. Confirm target membership in Xcode.
- **BUNDLE-DEBUG-LAUNCH-ARGS** conservatively flags direct Swift reads of
  ProcessInfo.processInfo.arguments outside a positive #if DEBUG guard, including
  aliases assigned for later use. This is a source scan and cannot resolve arbitrary
  Swift expressions. Use an explicit DEBUG block around test and demo overrides.
