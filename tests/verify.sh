#!/bin/sh
# Battery for realm-which-change. L0: realm.yml declares version 0.1.4 and the requires map of the
# realms its views read. L1: every view answers BY NAME without an error.
#
#   APPLIANCE=http://127.0.0.1:11043 AUTH=user:pass sh tests/verify.sh
# The battery's own tests: python3 tests/verify_test.py (a stub server, no world needed).
#
# This realm adds no data of its own: its views join a cluster's pods and logs, a log store, a
# repository's source and its history. Every variable below is required, and so is AUTH (or
# EMBABEL_AUTH). A run with one unset fails, naming it, before it calls any view:
#   NAMESPACE, APP, REPO (owner/repo)   WhatBrokeInProduction, RunningVersions (a reachable cluster)
#   SERVICE, REPO                       WhatBrokeFromLogs, StartupFailureFromLogs, PoolExhaustionCause (a log store)
#   PROJECT (repo URL @ full sha)       ConnectionHeldAcrossRemoteCall, StartupFailureCause, FailuresAndTheirChanges
#   FINGERPRINT, PROJECT                WhichChange
# WhichChange, FailuresAndTheirChanges and WhatBrokeFromLogs must also return the row in
# tests/fixtures/expected-rows.json, the same row as the PetClinic capture in tests/fixtures/WhatBrokeFromLogs.json.
# The last line on success is exactly `ALL CHECKS PASS`; any failure exits nonzero.
set -e
cd "$(dirname "$0")/.."
exec python3 tests/verify.py "$@"
