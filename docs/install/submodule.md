# Deliver a pinned submodule to a SHA-1 project offline

Git cannot directly record a SHA-256 commit as a gitlink in a SHA-1 project. Export a separate SHA-1 snapshot from a trusted, reviewed SEAP commit instead. Use Python 3.11+ and a recent Git with SHA-256 repository and `--no-lazy-fetch` support. From the SEAP checkout root, replace `REVIEWED_SHA256_COMMIT` with the full 64-character lowercase commit ID, not a branch or `HEAD`:

```sh
python installers/export_submodule.py --source . --commit REVIEWED_SHA256_COMMIT --output ../seap-reviewed.bundle
```

The command writes a standalone Git bundle at a new path. Use an existing, trusted directory outside the source checkout and its Git directories, on a filesystem that supports hard links for the final no-overwrite write. The exporter reads the selected commit's tree, not the index or worktree; all required tree and blob objects must be present locally, and nested submodules are not supported. It preserves committed file bytes, executable bits and symlinks. It does not fetch, publish, change source refs or rewrite history. The bundle contains one parentless SHA-1 commit on `main`, not the source history. The same source commit produces the same snapshot commit ID. Keep the bundle and record both IDs printed in the JSON receipt (`source_sha256` and `snapshot_sha1`); the source ID in the new commit is provenance, not a signature or proof of review.

Materialize the bundle as a local bare repository. In a disposable SHA-1 project checkout, use a trusted **absolute local path** to that repository in place of `ABSOLUTE_LOCAL_SNAPSHOT_REPO`. Verify that `rev-parse HEAD` matches the receipt's `snapshot_sha1` before staging the pin:

```sh
git clone --bare ../seap-reviewed.bundle ABSOLUTE_LOCAL_SNAPSHOT_REPO
git -C ABSOLUTE_LOCAL_SNAPSHOT_REPO rev-parse HEAD
# From the SHA-1 project checkout:
git -c protocol.file.allow=always submodule add --name seap -- ABSOLUTE_LOCAL_SNAPSHOT_REPO vendor/seap
git -C vendor/seap rev-parse HEAD
git diff --cached --submodule=short
```

Quote paths that contain spaces. Review and commit `.gitmodules` and the `vendor/seap` gitlink together in the project. That gitlink must contain the **SHA-1 snapshot ID**, not the SHA-256 source ID. A receiving clone does not get the bundle from the project commit. It needs the same trusted bundle (or its materialized repository) locally. If the path in `.gitmodules` is not usable, materialize the bundle as above and set a clone-local URL without editing the recorded pin:

```sh
git submodule init -- vendor/seap
git config --local submodule.seap.url ABSOLUTE_LOCAL_SNAPSHOT_REPO
git -c protocol.file.allow=always submodule update --init --checkout -- vendor/seap
git -C vendor/seap rev-parse HEAD
```

Verify the received SHA-1 ID against the recorded gitlink and receipt, then preview the installer from `vendor/seap`. Do not use `submodule update --remote` or enable the file protocol globally. To update or roll back, select the corresponding reviewed gitlink and keep its bundle available.

[Back to installation](../install.md)
