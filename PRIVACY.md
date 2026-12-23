# Trip Memories privacy and consent

Notice version: **enrollment-v1** (enrollment). Per-search consent version: **biometric-search-v2**.

Trip Memories is a private album for eight friends from one trip. Facial recognition is used only to find enrolled, consenting participants in the private trip photographs and videos. The shared trip code admits invited group visitors; a selfie personalizes discovery and is **not identity proof** or a separate account login.

## Information processed

The administrator records each participant's slot, display name, consent notice version and timestamp, enrollment status and any withdrawal timestamp. Three to five reference photographs are used to create numerical face embeddings. Those embeddings and face detections/matches for consenting participants are stored in a server-only database. Unmatched faces are not identified, enrolled, or retained as biometric templates.

Search visitors expressly consent before sending a selfie. Search uploads are encrypted in private temporary storage so a separate worker can process them. Search embeddings are used in memory and are not persisted. We store a temporary access session, consent version, search/result metadata and authorized export records. Private originals remain unmodified in Google Drive. Complete group images can contain other people; withdrawing biometric consent does not itself erase original photographs or previously saved downloads.

## Consent procedure

1. Give each friend this notice and explain the configured model/provider, purpose, retention and deletion contact.
2. Obtain their explicit informed permission before submitting any enrollment references or indexing their face. The administrator personally verifies the person's request and records the agreed notice version using `--consent-received --notice-version enrollment-v1`.
3. Use only that person's own reference images. Reject no-face, multiple-face, low-quality, unsupported or oversized submissions. Do not enroll bystanders.
4. Show the separate search consent checkbox for every submitted reference set.
5. Set `PRIVACY_CONTACT` to a route the eight friends can actually use to reach the administrator. No automated email or public identity-verification system is required.

## Retention and deletion

| Data | Retention / deletion |
| --- | --- |
| Raw enrollment/search uploads | Encrypted while queued; eligible for deletion immediately after completion or terminal failure; default expiry 30 minutes. Expired uploads cannot be processed. |
| Temporary inference crops/vectors | Memory only; no raw face crops persisted. Worker scratch originals are private and removed on completion/failure. Crash leftovers are reaped once their lease is no longer active. |
| Participant reference vectors / indexed biometric detections | Only while enrollment consent is active; deleted transactionally on withdrawal/deletion. |
| Search sessions/results | Default one-hour access, immediately invalidatable; expired records cleaned independently of media work. |
| Generated ZIPs/clips | Private and session-bound, default one-hour expiry; session deletion/withdrawal invalidates access immediately and schedules physical deletion. |
| Full-image thumbnails / compatible playback copies | Private derivatives of the original media, replaced/removed after source changes; originals and whole-image previews remain distinct from biometric templates. |
| Minimal consent/audit/job metadata | Retained for operation and consent history; no raw selfies, embeddings, codes, credentials or unrestricted private links in logs. Participant deletion clears the named participant record and its biometric associations. |

The reconciler normally handles expired/deletion-eligible objects on its next cycle. A backlog or provider outage can delay physical object deletion; access is still denied immediately. The staging encryption key is server-only and must be kept consistent between API and workers. Managed PostgreSQL/Storage at-rest encryption and backup retention are provider settings, not a claim of forensic memory or backup erasure.

## Withdrawal or participant deletion

Contact the trip administrator. Because there are no permanent accounts, the administrator personally verifies the request; a shared code or a face match alone cannot authorize deleting another friend's enrollment.

```sh
python -m app.cli revoke SLOT
python -m app.cli revoke SLOT --delete-participant
```

Withdrawal marks consent withdrawn, removes reference vectors, participant-associated detections, matches and appearances, and invalidates all temporary visitor searches/exports to remove mixed-person derivatives. Workers check the current consent epoch and commit under the same lock as withdrawal, so a stale worker cannot commit biometric results after revocation. In-flight native computation may finish its current call but its result cannot be saved. Remaining consenting participants are reindexed.

Deleting a participant removes their ID/name record and replaces the numbered slot with an empty identity. The CLI never sends deletion authority to the browser. Existing saved device downloads and the original Drive files are not deleted by biometric withdrawal. Request original-media deletion separately from the Drive folder owner.

## Backups and recovery

The administrator must configure and disclose the provider's actual backup retention/deletion lag. Backups can contain older embeddings until they expire. After restoring an older backup, keep the application offline, reconcile any consent withdrawals since the backup, reapply `revoke`, invalidate visitor sessions, then reindex before admitting visitors. See the recovery guide in DEPLOYMENT.md. No claim is made that server deletion can recall third-party/device copies or immediately purge a provider's historical backups.
