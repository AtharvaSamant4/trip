# Implementation stages

The repository was extended from the original milestone commit rather than discarded. The master build directive superseded its architecture-review gate.

Implemented: forward schema/role migrations; hashed code sessions; private enrollment/consent CLI; licensed local model adapters; real Drive and storage clients; leased durable jobs and queue isolation; real photo/video inference; persisted searches; protected originals/ranges; bounded ZIPs and clips; consent deletion and cleanup; mobile visitor flow; setup/deployment/calibration tools and regression/real-model/database/worker/browser tests.

Credentialed provider verification, native-device acceptance and cloud provisioning are explicitly distinguished in DEPLOYMENT.md and KNOWN_LIMITATIONS.md. They are not replaced with fake production results.
