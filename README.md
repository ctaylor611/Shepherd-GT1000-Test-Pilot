# Shepherd GT-1000 Test Pilot — macOS Apple Silicon

Read-only hardware validation utility for BOSS GT-1000 / GT-1000CORE support.

## Safety scope

This build sends only:

- Universal MIDI Identity Request
- Roland RQ1 data-read requests

It does **not** include GT-1000 DT1 parameter-write controls.

## What the volunteer does

1. Connect the GT-1000 or GT-1000CORE to the Mac by USB/MIDI.
2. Open **Shepherd GT-1000 Test Pilot.app**.
3. Run **Offline Protocol Self-Test**.
4. Select the GT-1000 MIDI IN and OUT ports and click **Connect**.
5. Click **Detect GT-1000 (Identity Request)**.
6. Click **Read Current Temporary Patch Name**.
7. Confirm the name shown by Shepherd matches the name on the processor.
8. Click **Save Test Report...** and send the report back to the developer.

## macOS security notice

This early test build is not notarized with an Apple Developer ID. macOS may block the first launch. If the tester is comfortable proceeding, Control-click the app, choose **Open**, then confirm **Open**. Do not disable Gatekeeper globally.

The GitHub Actions workflow ad-hoc signs the generated app so the bundle is internally consistent, but ad-hoc signing is **not** the same as Apple Developer ID signing/notarization.

## Build target

The included GitHub Actions workflow uses GitHub's standard `macos-15` Apple Silicon runner and verifies `arm64` before building the `.app`.
