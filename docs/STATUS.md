# Verification scope

The source tree combines a filtered development export with selected files from the supplied 7.0 installer. This is a reconstruction. Some code may be newer than those restored components. Check differences against the original workspace before adopting it as the main development branch.

## What the preview tests cover

The portable Python suite checks local HTTP responses, privacy of validation errors, module imports, role lookup, a mocked single-slot queue, Turkish normalization, and dialogue timing with silent fixtures. Vitest exercises UI contracts using mocks. Neither suite validates actual GPU throughput, upload permissions, all releases of each provider, nor clean Windows setup. The Windows CI job builds locally and does not publish a release.

## Before distributing binaries

1. Confirm ownership and project licensing. Rebuild from a clean checkout. Check app settings, model downloads, redistributable licenses, dependencies and hashes. Recreate an accurate software inventory from the final artifacts. The dependency manifest does not provide a pinned SHA-256 for every optional component.
2. Review the root THIRD_PARTY_NOTICES.txt. Run the UI build and use PowerShell 7 with the .NET 8 SDK to run `./scripts/build_windows_release.ps1` in an isolated working copy. This script replaces staging folders. It does not supply Python, inference servers, media engines or weights.
3. On a disposable Windows machine, test installation, an empty profile, a manual draft, media export, restart and uninstall. Also test missing dependencies, low memory and cancellation. Inspect output and debug metadata for local paths or secrets. Sign and hash the final binaries before public distribution.
4. Treat n8n examples as optional. All 14 supplied workflows are inactive. The historical recovery workflow WF12 is missing. Do not rely on automatic recovery or enable production publishing.
5. The source tree includes legacy settings and example drive paths. Check the actual model location. The Windows launcher, WebView2, DPAPI, live Telegram, OAuth, social uploads and real video generation require separate tests.

## Rollback

Keep your prior workspace and installer separate. Stop the preview with Ctrl+C. Reopen the old workspace only after verifying that the previous service is stopped. Never copy a test database into a production profile.
